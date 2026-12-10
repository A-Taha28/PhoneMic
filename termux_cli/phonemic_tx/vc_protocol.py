"""Shared wire protocol, HMAC room auth, discovery, playback, and mixer for `phonemic voicechat`."""

from __future__ import annotations

import array
from collections import deque
import hashlib
import hmac
import json
import math
import os
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import time
from dataclasses import dataclass, field

from . import DEFAULT_VC_PORT
from .discovery import USB_TETHER_CANDIDATES, get_local_interfaces

VC_SAMPLE_RATE = 16000
VC_CHANNELS = 1
VC_FRAME_SAMPLES = 160  # 10 ms at 16 kHz mono
VC_FRAME_BYTES = VC_FRAME_SAMPLES * 2  # 320 bytes s16le

CTRL_DISCOVER = b"PMVD"
CTRL_ROOM_INFO = b"PMVR"
CTRL_JOIN = b"PMVJ"
CTRL_JOIN_ACK = b"PMVK"
CTRL_PEER_SYNC = b"PMVP"
CTRL_LEAVE = b"PMVL"
AUDIO_MAGIC = b"PMVA"

# magic(4s) + room_token(8s) + sender_id(I) + seq(I) + sample_rate(H) + channels(B) + flags(B)
AUDIO_HEADER_STRUCT = struct.Struct("!4s8sIIHBB")
AUDIO_FLAG_WALKIE = 0x01
AUDIO_FLAG_AUTH_MAC = 0x02
VC_PROTO_VERSION = 2
VC_KDF_ITERATIONS = 10000
VC_MAC_BYTES = 16
NONCE_TTL_S = 600.0
NONCE_GRACE_S = 5.0


class RoomJoinError(RuntimeError):
    """Raised when discovering, authenticating, or joining a voice room fails."""


def normalize_platform_id(platform_raw: str = "", device_model: str = "") -> str:
    p = str(platform_raw or "").strip().lower()
    if p in ("android", "linux", "windows", "termux"):
        return p
    d = str(device_model or "").strip().lower()
    if "termux" in d:
        return "termux"
    if "windows" in d or "win32" in d or "win64" in d or "microsoft" in d:
        return "windows"
    if any(k in d for k in ("linux", "ubuntu", "debian", "fedora", "arch", "manjaro", "mint")):
        return "linux"
    if d:
        return "android"
    return "unknown"


@dataclass
class DiscoveredRoom:
    room_id: str
    room_name: str
    has_password: bool
    nonce: str
    host_name: str
    host_device: str
    host_ip: str
    port: int
    peer_count: int = 1
    mode_hint: str = "voicechat"
    rtt_ms: float = 0.0
    host_platform: str = "unknown"
    proto_version: int = 1
    kdf_salt: str = ""
    kdf_iter: int = VC_KDF_ITERATIONS


@dataclass
class PeerInfo:
    peer_id: int
    nickname: str
    device_model: str
    ip: str
    mode: str = "voicechat"  # "voicechat" or "walkie"
    is_host: bool = False
    is_self: bool = False
    talking: bool = False
    muted: bool = False
    active_speaker: bool = False
    level_db: float = -60.0
    rx_packets: int = 0
    tx_packets: int = 0
    last_seen_ago_ms: int = 0
    platform: str = "unknown"


@dataclass
class VoiceChatSnapshot:
    state: str = "starting"  # starting, connecting, active, closed, stopped, error
    status_message: str = "Initializing..."
    role: str = "client"  # "host" or "client"
    mode: str = "voicechat"  # "voicechat" or "walkie"
    room_id: str = ""
    room_name: str = ""
    has_password: bool = False
    host_ip: str = ""
    port: int = DEFAULT_VC_PORT
    self_peer_id: int = 0
    self_nickname: str = ""
    self_device: str = ""
    talking: bool = False
    muted: bool = False
    deafened: bool = False
    speaker_auto_muted: bool = False
    gain_db: float = 0.0
    speaker_volume: float = 1.0
    backend_name: str = ""
    playback_name: str = ""
    mic_level: float = 0.0
    mic_db: float = -60.0
    mic_peak_hold_db: float = -60.0
    speaker_db: float = -60.0
    packets_tx: int = 0
    packets_rx: int = 0
    uptime_sec: float = 0.0
    wakelock_active: bool = False
    active_speaker_id: int = 0
    active_speaker_name: str = ""
    peers: list[PeerInfo] = field(default_factory=list)
    events: list[str] = field(default_factory=list)


def make_password_proof(room_name: str, password: str, nonce: str) -> str:
    """Compute non-reusable HMAC-SHA256 proof bound to room name + nonce."""
    key = (password or "").encode("utf-8")
    msg = f"phonemic-vc:{room_name}:{nonce}".encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def verify_password_proof(room_name: str, expected_password: str, nonce: str, proof: str) -> bool:
    expected = make_password_proof(room_name, expected_password, nonce)
    return hmac.compare_digest(expected, str(proof or ""))


def derive_room_token(room_id: str, room_name: str, password: str) -> bytes:
    """Derive compact 8-byte binary room token shared only after join verification."""
    raw = f"{room_id}\x00{room_name}\x00{password or ''}".encode("utf-8")
    return hashlib.sha256(raw).digest()[:8]


def _safe_int(val, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        return int(val)
    except (TypeError, ValueError, OverflowError):
        return default


def derive_vc_master_key(room_name: str, password: str, kdf_salt: str, iterations: int = VC_KDF_ITERATIONS) -> bytes:
    iters = max(1000, min(100000, int(iterations or VC_KDF_ITERATIONS)))
    pw_bytes = (password or "").encode("utf-8")
    salt_bytes = f"phonemic-vc-salt:{kdf_salt}:{room_name}".encode("utf-8")
    return hashlib.pbkdf2_hmac("sha256", pw_bytes, salt_bytes, iters, dklen=32)


def make_password_proof_v2(master_key: bytes, room_name: str, nonce: str) -> str:
    msg = f"phonemic-vc-v2:{room_name}:{nonce}".encode("utf-8")
    return hmac.new(master_key, msg, hashlib.sha256).hexdigest()


def verify_password_proof_v2(master_key: bytes, room_name: str, nonce: str, proof: str) -> bool:
    expected = make_password_proof_v2(master_key, room_name, nonce)
    return hmac.compare_digest(expected, str(proof or ""))


def derive_vc_session_key(master_key: bytes, room_token: bytes) -> bytes:
    tok = (room_token or b"")[:8].ljust(8, b"\x00")
    return hmac.new(master_key, b"phonemic-vc-session:" + tok, hashlib.sha256).digest()


def _hmac_tag16(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()[:VC_MAC_BYTES]


def sign_ctrl_payload(magic: bytes, payload: dict, session_key: bytes, canonical_msg: bytes) -> bytes:
    out = dict(payload)
    out["auth"] = _hmac_tag16(session_key, canonical_msg).hex()
    return encode_ctrl_packet(magic, out)


def verify_ctrl_mac(payload: dict, session_key: bytes, canonical_msg: bytes) -> bool:
    tag_hex = str(payload.get("auth") or "")
    if len(tag_hex) != VC_MAC_BYTES * 2:
        return False
    expected = _hmac_tag16(session_key, canonical_msg).hex()
    return hmac.compare_digest(expected, tag_hex.lower())


def canonical_pmvp_client(room_token_hex: str, peer_id: int, cseq: int, muted: bool, nickname: str) -> bytes:
    nick_bytes = (nickname or "").encode("utf-8")
    return f"PMVP|C|{room_token_hex}|{int(peer_id)}|{int(cseq)}|{1 if muted else 0}|{len(nick_bytes)}:".encode("utf-8") + nick_bytes


def canonical_pmvp_host(room_id: str, cseq: int, is_visible: bool, roster: list[dict], active_speaker_id: int) -> bytes:
    ids_csv = ",".join(str(_safe_int(p.get("peer_id"), 0)) for p in roster if isinstance(p, dict))
    return f"PMVP|H|{room_id}|{int(cseq)}|{1 if is_visible else 0}|{len(roster)}|{ids_csv}|{int(active_speaker_id)}".encode("utf-8")


def canonical_pmvl_client(room_token_hex: str, peer_id: int, cseq: int) -> bytes:
    return f"PMVL|C|{room_token_hex}|{int(peer_id)}|{int(cseq)}".encode("utf-8")


def canonical_pmvl_host(room_id: str, cseq: int, peer_id: int, kicked: bool, reason: str) -> bytes:
    reason_bytes = (reason or "").encode("utf-8")
    return f"PMVL|H|{room_id}|{int(cseq)}|{int(peer_id)}|{1 if kicked else 0}|{len(reason_bytes)}:".encode("utf-8") + reason_bytes


def encode_ctrl_packet(magic: bytes, payload: dict) -> bytes:
    return magic + json.dumps(payload, separators=(",", ":")).encode("utf-8")


def decode_ctrl_packet(data: bytes) -> tuple[bytes, dict] | None:
    if len(data) < 6:
        return None
    magic = data[:4]
    if magic not in (CTRL_DISCOVER, CTRL_ROOM_INFO, CTRL_JOIN, CTRL_JOIN_ACK, CTRL_PEER_SYNC, CTRL_LEAVE):
        return None
    try:
        obj = json.loads(data[4:].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(obj, dict):
        return None
    return magic, obj


def pack_vc_audio(
    room_token: bytes,
    sender_id: int,
    seq: int,
    pcm16: bytes,
    sample_rate: int = VC_SAMPLE_RATE,
    channels: int = VC_CHANNELS,
    is_walkie: bool = False,
    session_key: bytes | None = None,
) -> bytes:
    tok = (room_token or b"")[:8].ljust(8, b"\x00")
    flags = AUDIO_FLAG_WALKIE if is_walkie else 0
    if session_key:
        flags |= AUDIO_FLAG_AUTH_MAC
    hdr = AUDIO_HEADER_STRUCT.pack(
        AUDIO_MAGIC,
        tok,
        int(sender_id) & 0xFFFFFFFF,
        int(seq) & 0xFFFFFFFF,
        int(sample_rate) & 0xFFFF,
        int(channels) & 0xFF,
        flags & 0xFF,
    )
    body = hdr + pcm16
    if session_key:
        return body + _hmac_tag16(session_key, body)
    return body


def sign_vc_audio(data: bytes, session_key: bytes) -> bytes:
    if len(data) < AUDIO_HEADER_STRUCT.size:
        return data
    magic, tok, sender_id, seq, rate, ch, flags = AUDIO_HEADER_STRUCT.unpack_from(data, 0)
    if magic != AUDIO_MAGIC:
        return data
    pcm = (
        data[AUDIO_HEADER_STRUCT.size:-VC_MAC_BYTES]
        if (flags & AUDIO_FLAG_AUTH_MAC) and len(data) >= AUDIO_HEADER_STRUCT.size + VC_MAC_BYTES
        else data[AUDIO_HEADER_STRUCT.size:]
    )
    hdr = AUDIO_HEADER_STRUCT.pack(magic, tok, sender_id, seq, rate, ch, flags | AUDIO_FLAG_AUTH_MAC)
    body = hdr + pcm
    return body + _hmac_tag16(session_key, body)


def strip_vc_audio_mac(data: bytes) -> bytes:
    if len(data) < AUDIO_HEADER_STRUCT.size:
        return data
    magic, tok, sender_id, seq, rate, ch, flags = AUDIO_HEADER_STRUCT.unpack_from(data, 0)
    if magic != AUDIO_MAGIC or not (flags & AUDIO_FLAG_AUTH_MAC):
        return data
    if len(data) < AUDIO_HEADER_STRUCT.size + VC_MAC_BYTES:
        return data
    hdr = AUDIO_HEADER_STRUCT.pack(magic, tok, sender_id, seq, rate, ch, flags & ~AUDIO_FLAG_AUTH_MAC)
    return hdr + data[AUDIO_HEADER_STRUCT.size:-VC_MAC_BYTES]


def verify_vc_audio_mac(data: bytes, session_key: bytes) -> bool:
    if not session_key or len(data) < AUDIO_HEADER_STRUCT.size + VC_MAC_BYTES:
        return False
    magic, _tok, _sid, _seq, _rate, _ch, flags = AUDIO_HEADER_STRUCT.unpack_from(data, 0)
    if magic != AUDIO_MAGIC or not (flags & AUDIO_FLAG_AUTH_MAC):
        return False
    signed_part = data[:-VC_MAC_BYTES]
    tag = data[-VC_MAC_BYTES:]
    return hmac.compare_digest(_hmac_tag16(session_key, signed_part), tag)


def unpack_vc_audio(data: bytes) -> tuple[bytes, int, int, int, int, int, bytes] | None:
    if len(data) < AUDIO_HEADER_STRUCT.size:
        return None
    magic, tok, sender_id, seq, rate, ch, flags = AUDIO_HEADER_STRUCT.unpack_from(data, 0)
    if magic != AUDIO_MAGIC:
        return None
    if flags & AUDIO_FLAG_AUTH_MAC:
        if len(data) < AUDIO_HEADER_STRUCT.size + VC_MAC_BYTES:
            return None
        pcm = data[AUDIO_HEADER_STRUCT.size:-VC_MAC_BYTES]
    else:
        pcm = data[AUDIO_HEADER_STRUCT.size:]
    return tok, sender_id, seq, rate, ch, flags, pcm


def apply_pcm16_ramp(
    pcm16: bytes,
    start_gain: float,
    end_gain: float,
    ramp_samples: int | None = None,
    reverse: bool = False,
) -> bytes:
    """Linearly ramp s16le mono PCM samples cleanly to prevent step clicks/crackles."""
    usable = len(pcm16) - (len(pcm16) % 2)
    if usable <= 0:
        return pcm16
    arr = array.array("h")
    arr.frombytes(pcm16[:usable])
    if sys.byteorder == "big":
        arr.byteswap()
    if reverse:
        arr.reverse()
    n = len(arr)
    limit = n if ramp_samples is None else max(1, min(n, int(ramp_samples)))
    denom = max(1, limit - 1) if limit > 1 else 1
    sg = float(start_gain)
    eg = float(end_gain)
    for i in range(n):
        t = (i / denom) if i < limit else 1.0
        g = sg + (eg - sg) * t
        v = int(round(arr[i] * g))
        if v > 32767:
            v = 32767
        elif v < -32768:
            v = -32768
        arr[i] = v
    if sys.byteorder == "big":
        arr.byteswap()
    return arr.tobytes()


class PeerJitterBuffer:
    """Per-peer 10 ms jitter cushion with startup prefill, smooth fade-in, and reversed-taper PLC."""

    def __init__(self, prebuffer_frames: int = 8, max_frames: int = 26):
        self.prebuffer_frames = max(1, int(prebuffer_frames))
        self.max_frames = max(self.prebuffer_frames + 6, int(max_frames))
        self.queue: deque[bytes] = deque()
        self.primed = False
        self.last_push_at = 0.0
        self.last_frame = b""
        self.miss_streak = 0
        self.need_fade_in = False

    def push(self, pcm16: bytes, now: float | None = None):
        if not pcm16:
            return
        t = time.monotonic() if now is None else float(now)
        # Split multi-frame payloads into uniform VC_FRAME_BYTES slices cleanly
        if len(pcm16) > VC_FRAME_BYTES and (len(pcm16) % VC_FRAME_BYTES == 0):
            for off in range(0, len(pcm16), VC_FRAME_BYTES):
                self._push_one(pcm16[off : off + VC_FRAME_BYTES], t)
            return
        self._push_one(pcm16, t)

    def _push_one(self, frame: bytes, t: float):
        if len(frame) < VC_FRAME_BYTES:
            frame = frame.ljust(VC_FRAME_BYTES, b"\x00")
        elif len(frame) > VC_FRAME_BYTES:
            frame = frame[:VC_FRAME_BYTES]
        target_trim = min(self.max_frames - 4, max(self.prebuffer_frames + 4, 14))
        while len(self.queue) >= self.max_frames:
            self.queue.popleft()
        if len(self.queue) > target_trim and len(self.queue) > self.prebuffer_frames + 10:
            while len(self.queue) > target_trim:
                self.queue.popleft()
        self.queue.append(frame)
        self.last_push_at = t

    def pop(self, now: float | None = None) -> bytes | None:
        t = time.monotonic() if now is None else float(now)
        if not self.primed:
            if len(self.queue) >= self.prebuffer_frames:
                self.primed = True
                self.need_fade_in = True
                self.miss_streak = 0
            elif self.queue and self.last_push_at > 0.0 and (t - self.last_push_at) >= 0.085:
                # Flush short end-of-phrase burst instead of leaving <80 ms audio stranded
                self.primed = True
                self.need_fade_in = True
                self.miss_streak = 0
            else:
                return None

        if self.queue:
            frame = self.queue.popleft()
            self.miss_streak = 0
            if self.need_fade_in:
                frame = apply_pcm16_ramp(frame, 0.0, 1.0, ramp_samples=48)
                self.need_fade_in = False
            self.last_frame = frame
            return frame

        self.miss_streak += 1
        if self.miss_streak == 1 and self.last_frame:
            # Mirror previous frame so waveform starts cleanly at exact last boundary sample (no click)
            return apply_pcm16_ramp(self.last_frame, 0.78, 0.22, reverse=True)
        if self.miss_streak == 2 and self.last_frame:
            return apply_pcm16_ramp(self.last_frame, 0.22, 0.0, reverse=False)
        self.primed = False
        self.last_frame = b""
        return None


def mix_pcm16_frames(frames: list[bytes], volume: float = 1.0) -> tuple[bytes, float]:
    """Mix one or more s16le mono PCM frames cleanly with soft headroom limiting. Returns (bytes, db)."""
    if not frames:
        return b"", -60.0
    vol = max(0.0, min(2.0, float(volume)))

    if len(frames) == 1 and abs(vol - 1.0) < 1e-3:
        raw = frames[0]
        arr = array.array("h")
        arr.frombytes(raw[: len(raw) - (len(raw) % 2)])
        if sys.byteorder == "big":
            arr.byteswap()
        if not arr:
            return b"", -60.0
        sq_sum = 0.0
        for s in arr:
            sq_sum += s * s
        rms = math.sqrt(sq_sum / len(arr)) / 32768.0
        db = 20.0 * math.log10(max(rms, 1e-5))
        return raw, max(-60.0, min(0.0, db))

    arrays: list[array.array] = []
    min_len = 10**9
    for raw in frames:
        usable = len(raw) - (len(raw) % 2)
        if usable <= 0:
            continue
        a = array.array("h")
        a.frombytes(raw[:usable])
        if sys.byteorder == "big":
            a.byteswap()
        arrays.append(a)
        if len(a) < min_len:
            min_len = len(a)

    if not arrays or min_len <= 0:
        return b"", -60.0

    out = array.array("h", [0] * min_len)
    sq_sum = 0.0
    if len(arrays) == 1:
        src = arrays[0]
        for i in range(min_len):
            v = int(round(src[i] * vol))
            if v > 32767:
                v = 32767
            elif v < -32768:
                v = -32768
            out[i] = v
            sq_sum += v * v
    else:
        summed = [0] * min_len
        max_abs = 0
        for i in range(min_len):
            acc = 0
            for src in arrays:
                acc += src[i]
            if vol != 1.0:
                acc = int(round(acc * vol))
            summed[i] = acc
            a_acc = -acc if acc < 0 else acc
            if a_acc > max_abs:
                max_abs = a_acc
        headroom_scale = (32767.0 / max_abs) if max_abs > 32767 else 1.0
        for i in range(min_len):
            acc = int(round(summed[i] * headroom_scale)) if headroom_scale < 1.0 else summed[i]
            if acc > 32767:
                acc = 32767
            elif acc < -32768:
                acc = -32768
            out[i] = acc
            sq_sum += acc * acc

    if sys.byteorder == "big":
        out.byteswap()
    rms = math.sqrt(sq_sum / min_len) / 32768.0
    db = 20.0 * math.log10(max(rms, 1e-5))
    return out.tobytes(), max(-60.0, min(0.0, db))


def _vc_probe_targets(prefer_usb: bool = False) -> tuple[list[str], list[tuple[str, int]]]:
    nics = get_local_interfaces()
    targets: list[str] = []
    seen: set[str] = set()

    def add(ip: str | None):
        if ip and ip not in seen:
            seen.add(ip)
            targets.append(ip)

    if prefer_usb:
        for ip in USB_TETHER_CANDIDATES:
            add(ip)
    add("255.255.255.255")
    for nic in nics:
        add(nic.broadcast)
    if not prefer_usb:
        for ip in USB_TETHER_CANDIDATES:
            add(ip)
    add("127.0.0.1")

    sweep_bases: list[tuple[str, int]] = []
    for nic in nics:
        if nic.subnet_prefix:
            try:
                my_host = int(nic.ip.split(".")[-1])
            except ValueError:
                my_host = -1
            sweep_bases.append((nic.subnet_prefix, my_host))
    return targets, sweep_bases


def discover_rooms(
    port: int = DEFAULT_VC_PORT,
    timeout: float = 1.2,
    prefer_usb: bool = False,
    room_name_filter: str = "",
    explicit_host: str = "",
) -> list[DiscoveredRoom]:
    """Scan local LAN / USB subnets (or explicit host) for active PhoneMic Voice Chat rooms."""
    if explicit_host.strip():
        targets = [explicit_host.strip()]
        sweep_bases: list[tuple[str, int]] = []
    else:
        targets, sweep_bases = _vc_probe_targets(prefer_usb=prefer_usb)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.settimeout(0.15)
    req = encode_ctrl_packet(CTRL_DISCOVER, {"room_name": room_name_filter.strip(), "nonce_req": secrets.token_hex(4)})
    started = time.monotonic()

    def _blast(dsts: list[str]):
        for dst in dsts:
            try:
                sock.sendto(req, (dst, int(port)))
            except OSError:
                pass

    _blast(targets)
    found: dict[tuple[str, int, str], DiscoveredRoom] = {}
    last_blast = started
    swept = False
    try:
        while time.monotonic() - started < timeout:
            now = time.monotonic()
            if not found and not swept and (now - started) >= 0.35 and sweep_bases:
                swept = True
                for base, my_host in sweep_bases:
                    for host_num in range(1, 255):
                        if host_num == my_host:
                            continue
                        try:
                            sock.sendto(req, (f"{base}.{host_num}", int(port)))
                        except OSError:
                            pass
                        if host_num % 48 == 0:
                            time.sleep(0.002)
            elif now - last_blast >= 0.45:
                _blast(targets)
                last_blast = now
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            parsed = decode_ctrl_packet(data)
            if not parsed or parsed[0] != CTRL_ROOM_INFO:
                continue
            payload = parsed[1]
            r_name = str(payload.get("room_name") or "").strip()
            r_id = str(payload.get("room_id") or r_name).strip()
            if not r_name:
                continue
            host_dev = str(payload.get("host_device") or "")
            host_plat = normalize_platform_id(str(payload.get("host_platform") or ""), host_dev)
            key = (addr[0], addr[1], r_id)
            found[key] = DiscoveredRoom(
                room_id=r_id,
                room_name=r_name,
                has_password=bool(payload.get("has_password", False)),
                nonce=str(payload.get("nonce") or ""),
                host_name=str(payload.get("host_name") or addr[0]),
                host_device=host_dev,
                host_ip=addr[0],
                port=addr[1],
                peer_count=int(payload.get("peer_count", 1)),
                mode_hint=str(payload.get("mode_hint") or "voicechat"),
                rtt_ms=round((time.monotonic() - started) * 1000.0, 1),
                host_platform=host_plat,
                proto_version=max(1, _safe_int(payload.get("v", 1), 1)),
                kdf_salt=str(payload.get("kdf_salt") or ""),
                kdf_iter=max(1000, min(100000, _safe_int(payload.get("kdf_iter", VC_KDF_ITERATIONS), VC_KDF_ITERATIONS))),
            )
    finally:
        sock.close()
    return sorted(found.values(), key=lambda r: (r.rtt_ms, r.room_name.lower()))


class AudioPlaybackStream:
    """Thin live s16le mono PCM output sink (`pacat`, `sox play`, or `sounddevice`)."""

    def __init__(self, backend_name: str, proc=None, sd_stream=None, note: str = ""):
        self.backend_name = backend_name
        self.proc = proc
        self.sd_stream = sd_stream
        self.note = note
        self._closed = False

    def write(self, pcm16: bytes) -> bool:
        if self._closed or not pcm16:
            return False
        if self.proc is not None and self.proc.stdin is not None:
            try:
                self.proc.stdin.write(pcm16)
                self.proc.stdin.flush()
                return True
            except OSError:
                return False
        if self.sd_stream is not None:
            try:
                self.sd_stream.write(pcm16)
                return True
            except Exception:  # noqa: BLE001
                return False
        return True

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self.proc is not None:
            try:
                if self.proc.stdin is not None:
                    self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.terminate()
                self.proc.wait(timeout=0.5)
            except Exception:  # noqa: BLE001
                try:
                    self.proc.kill()
                except Exception:  # noqa: BLE001
                    pass
        if self.sd_stream is not None:
            try:
                self.sd_stream.stop()
                self.sd_stream.close()
            except Exception:  # noqa: BLE001
                pass


def open_playback_stream(rate: int = VC_SAMPLE_RATE, channels: int = VC_CHANNELS, no_audio: bool = False) -> AudioPlaybackStream:
    """Open lowest-latency local playback stream available on Termux / Linux."""
    if no_audio:
        return AudioPlaybackStream("silent", note="Audio playback disabled (--no-audio)")

    if shutil.which("pacat"):
        # Ensure PulseAudio daemon is up before spawning pacat (preserve OpenSL ES mic source too)
        if shutil.which("pactl"):
            try:
                chk = subprocess.run(["pactl", "info"], capture_output=True, timeout=2.0, check=False)
                if chk.returncode != 0:
                    rc_sles = subprocess.run(
                        ["pulseaudio", "--start", "--load=module-sles-source", "--exit-idle-time=-1"],
                        capture_output=True,
                        timeout=3.0,
                        check=False,
                    )
                    if rc_sles.returncode != 0:
                        subprocess.run(
                            ["pulseaudio", "--start", "--exit-idle-time=-1"],
                            capture_output=True,
                            timeout=3.0,
                            check=False,
                        )
            except Exception:  # noqa: BLE001
                pass
        cmd = [
            "pacat",
            "--playback",
            "--raw",
            f"--rate={int(rate)}",
            f"--channels={int(channels)}",
            "--format=s16le",
            "--latency-msec=120",
        ]
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, bufsize=0)
            return AudioPlaybackStream("pulse (pacat)", proc=proc)
        except OSError:
            pass

    sox_play = shutil.which("play") or shutil.which("sox")
    if sox_play:
        if os.path.basename(sox_play) == "play":
            cmd = [sox_play, "-q", "-t", "raw", "-r", str(int(rate)), "-c", str(int(channels)), "-e", "signed-integer", "-b", "16", "-L", "-"]
        else:
            cmd = [sox_play, "-q", "-t", "raw", "-r", str(int(rate)), "-c", str(int(channels)), "-e", "signed-integer", "-b", "16", "-L", "-", "-d"]
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, bufsize=0)
            return AudioPlaybackStream("sox (play)", proc=proc)
        except OSError:
            pass

    try:
        import sounddevice as sd

        st = sd.RawOutputStream(samplerate=int(rate), channels=int(channels), dtype="int16", blocksize=VC_FRAME_SAMPLES)
        st.start()
        return AudioPlaybackStream("sounddevice", sd_stream=st)
    except Exception:  # noqa: BLE001
        pass

    return AudioPlaybackStream(
        "none",
        note="No audio playback tool found (install `pkg install pulseaudio` or `sox` to hear peers)",
    )
