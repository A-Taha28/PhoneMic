"""Real-time full-duplex LAN Voice Chat room engine for Windows & Linux PC Receiver.

Wire-compatible with Android (`VoiceChatLanCoordinator.kt`) and Termux CLI (`vc_protocol.py`):
- UDP control discovery & sync packets: `PMVD`, `PMVR`, `PMVJ`, `PMVK`, `PMVP`, `PMVL`
- UDP binary audio frames: `PMVA` (!4s8sIIHBB + 16 kHz mono s16le 10 ms frames)
"""
from __future__ import annotations

import array
from collections import deque
import hashlib
import hmac
import json
import math
import os
import secrets
import socket
import struct
import sys
import threading
import time
from dataclasses import dataclass, field

try:
    import numpy as np
    HAS_NUMPY = True
except ModuleNotFoundError:  # pragma: no cover - stdlib fallback for minimal test environments
    np = None
    HAS_NUMPY = False

from . import system
from .const import (
    DEFAULT_VC_PORT,
    VC_CHANNELS,
    VC_FRAME_BYTES,
    VC_FRAME_SAMPLES,
    VC_MAGIC_AUDIO,
    VC_MAGIC_DISCOVER,
    VC_MAGIC_JOIN,
    VC_MAGIC_JOIN_ACK,
    VC_MAGIC_LEAVE,
    VC_MAGIC_PEER_SYNC,
    VC_MAGIC_ROOM_INFO,
    VC_SAMPLE_RATE,
)

AUDIO_HEADER_STRUCT = struct.Struct("!4s8sIIHBB")
AUDIO_FLAG_WALKIE = 0x01
AUDIO_FLAG_AUTH_MAC = 0x02
VC_PROTO_VERSION = 2
VC_KDF_ITERATIONS = 10000
VC_MAC_BYTES = 16
NONCE_TTL_S = 600.0
NONCE_GRACE_S = 5.0
ACTIVE_SPEAKER_HOLD_S = 0.55
VOICE_ACTIVE_THRESHOLD_DB = -52.0
ACTIVE_SPEAKER_HYSTERESIS_DB = 3.0
PEER_TIMEOUT_S = 12.0
HOST_HEARTBEAT_TIMEOUT_S = 10.0

PLATFORM_LABELS = {
    "android": "Android",
    "linux": "Linux",
    "windows": "Windows",
    "termux": "Termux",
    "unknown": "Device",
}

USB_TETHER_CANDIDATES = (
    "192.168.42.129",
    "192.168.42.1",
    "192.168.42.2",
    "192.168.42.255",
    "192.168.43.1",
    "192.168.43.255",
    "192.168.137.1",
    "192.168.137.255",
)


def current_platform_id() -> str:
    if system.IS_WIN:
        return "windows"
    if os.environ.get("TERMUX_VERSION") or "/com.termux/" in os.environ.get("PREFIX", ""):
        return "termux"
    if system.IS_LINUX or sys.platform.startswith("linux"):
        return "linux"
    if sys.platform.startswith("win"):
        return "windows"
    return "unknown"


def normalize_platform_id(platform_raw: str = "", device_model: str = "") -> str:
    p = str(platform_raw or "").strip().lower()
    if p in ("android", "linux", "windows", "termux"):
        return p
    d = str(device_model or "").strip().lower()
    if "termux" in d:
        return "termux"
    if "windows" in d or "win32" in d or "win64" in d or "microsoft" in d:
        return "windows"
    if any(k in d for k in ("linux", "ubuntu", "debian", "fedora", "arch", "manjaro", "mint", "gnome", "kde")):
        return "linux"
    if d:
        return "android"
    return "unknown"


def platform_label(platform_id: str) -> str:
    return PLATFORM_LABELS.get(platform_id or "unknown", "Device")


def default_device_label() -> str:
    try:
        host = (socket.gethostname() or "").strip()
    except OSError:
        host = ""
    if host:
        return f"{host} ({platform_label(current_platform_id())})"[:28]
    return "Windows PC" if system.IS_WIN else "Linux PC"


def default_nickname() -> str:
    try:
        host = (socket.gethostname() or "").strip()
    except OSError:
        host = ""
    if host:
        return host[:24]
    return "PC-Windows" if system.IS_WIN else "PC-Linux"


# ---------------------------------------------------------------------------
# Wire Helpers & HMAC Room Authentication
# ---------------------------------------------------------------------------

def _safe_int(val, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        return int(val)
    except (TypeError, ValueError, OverflowError):
        return default


def _safe_float(val, default: float = -60.0) -> float:
    if isinstance(val, bool) or val is None:
        return default
    try:
        f = float(val)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError, OverflowError):
        return default


def make_password_proof(room_name: str, password: str, nonce: str) -> str:
    key = (password or "").encode("utf-8")
    msg = f"phonemic-vc:{room_name}:{nonce}".encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def verify_password_proof(room_name: str, expected_password: str, nonce: str, proof: str) -> bool:
    expected = make_password_proof(room_name, expected_password, nonce)
    return hmac.compare_digest(expected, str(proof or ""))


def derive_room_token(room_id: str, room_name: str, password: str) -> bytes:
    raw = f"{room_id}\x00{room_name}\x00{password or ''}".encode("utf-8")
    return hashlib.sha256(raw).digest()[:8]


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
    if magic not in (
        VC_MAGIC_DISCOVER,
        VC_MAGIC_ROOM_INFO,
        VC_MAGIC_JOIN,
        VC_MAGIC_JOIN_ACK,
        VC_MAGIC_PEER_SYNC,
        VC_MAGIC_LEAVE,
    ):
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
        VC_MAGIC_AUDIO,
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
    if magic != VC_MAGIC_AUDIO:
        return data
    pcm = data[AUDIO_HEADER_STRUCT.size:-VC_MAC_BYTES] if (flags & AUDIO_FLAG_AUTH_MAC) and len(data) >= AUDIO_HEADER_STRUCT.size + VC_MAC_BYTES else data[AUDIO_HEADER_STRUCT.size:]
    hdr = AUDIO_HEADER_STRUCT.pack(magic, tok, sender_id, seq, rate, ch, flags | AUDIO_FLAG_AUTH_MAC)
    body = hdr + pcm
    return body + _hmac_tag16(session_key, body)


def strip_vc_audio_mac(data: bytes) -> bytes:
    if len(data) < AUDIO_HEADER_STRUCT.size:
        return data
    magic, tok, sender_id, seq, rate, ch, flags = AUDIO_HEADER_STRUCT.unpack_from(data, 0)
    if magic != VC_MAGIC_AUDIO or not (flags & AUDIO_FLAG_AUTH_MAC):
        return data
    if len(data) < AUDIO_HEADER_STRUCT.size + VC_MAC_BYTES:
        return data
    hdr = AUDIO_HEADER_STRUCT.pack(magic, tok, sender_id, seq, rate, ch, flags & ~AUDIO_FLAG_AUTH_MAC)
    return hdr + data[AUDIO_HEADER_STRUCT.size:-VC_MAC_BYTES]


def verify_vc_audio_mac(data: bytes, session_key: bytes) -> bool:
    if not session_key or len(data) < AUDIO_HEADER_STRUCT.size + VC_MAC_BYTES:
        return False
    magic, _tok, _sid, _seq, _rate, _ch, flags = AUDIO_HEADER_STRUCT.unpack_from(data, 0)
    if magic != VC_MAGIC_AUDIO or not (flags & AUDIO_FLAG_AUTH_MAC):
        return False
    signed_part = data[:-VC_MAC_BYTES]
    tag = data[-VC_MAC_BYTES:]
    return hmac.compare_digest(_hmac_tag16(session_key, signed_part), tag)


def unpack_vc_audio(data: bytes) -> tuple[bytes, int, int, int, int, int, bytes] | None:
    if len(data) < AUDIO_HEADER_STRUCT.size:
        return None
    magic, tok, sender_id, seq, rate, ch, flags = AUDIO_HEADER_STRUCT.unpack_from(data, 0)
    if magic != VC_MAGIC_AUDIO:
        return None
    if flags & AUDIO_FLAG_AUTH_MAC:
        if len(data) < AUDIO_HEADER_STRUCT.size + VC_MAC_BYTES:
            return None
        pcm = data[AUDIO_HEADER_STRUCT.size:-VC_MAC_BYTES]
    else:
        pcm = data[AUDIO_HEADER_STRUCT.size:]
    return tok, sender_id, seq, rate, ch, flags, pcm


def compute_pcm16_rms_db(pcm16: bytes) -> float:
    usable = len(pcm16) - (len(pcm16) % 2)
    if usable <= 0:
        return -60.0
    if not HAS_NUMPY:
        arr = array.array("h")
        arr.frombytes(pcm16[:usable])
        if sys.byteorder != "little":
            arr.byteswap()
        if not arr:
            return -60.0
        mean_sq = sum((s / 32768.0) ** 2 for s in arr) / len(arr)
        rms = math.sqrt(mean_sq)
        return -60.0 if rms <= 1e-5 else max(-60.0, min(0.0, 20.0 * math.log10(rms)))
    samples = np.frombuffer(pcm16[:usable], dtype="<i2").astype(np.float32) * (1.0 / 32768.0)
    if samples.size == 0:
        return -60.0
    rms = float(np.sqrt(np.mean(samples * samples)))
    if rms <= 1e-5:
        return -60.0
    return max(-60.0, min(0.0, 20.0 * math.log10(rms)))


def resample_mono_float(samples, src_rate: int, dst_rate: int):
    if not HAS_NUMPY:
        seq = list(samples)
        if not seq or src_rate == dst_rate or src_rate <= 0 or dst_rate <= 0:
            return seq
        dst_len = max(1, int(round(len(seq) * float(dst_rate) / float(src_rate))))
        if dst_len == len(seq):
            return seq
        scale = float(len(seq)) / float(dst_len)
        out = []
        n = len(seq)
        for i in range(dst_len):
            pos = i * scale
            idx0 = min(n - 1, int(pos))
            idx1 = min(n - 1, idx0 + 1)
            frac = pos - idx0
            out.append(float(seq[idx0]) * (1.0 - frac) + float(seq[idx1]) * frac)
        return out
    if samples.size == 0 or src_rate == dst_rate or src_rate <= 0 or dst_rate <= 0:
        return samples.astype(np.float32, copy=False)
    dst_len = max(1, int(round(samples.size * float(dst_rate) / float(src_rate))))
    if dst_len == samples.size:
        return samples.astype(np.float32, copy=False)
    x_old = np.linspace(0.0, 1.0, num=samples.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=dst_len, endpoint=False)
    return np.interp(x_new, x_old, samples).astype(np.float32)


def decode_vc_audio_to_16k_mono(pcm: bytes, sample_rate: int = VC_SAMPLE_RATE, channels: int = 1) -> bytes:
    """Normalize incoming PCM16 audio frame (any rate / 1-2 channels) into 16 kHz mono s16le."""
    ch = 2 if channels == 2 else 1
    stride = ch * 2
    usable = len(pcm) - (len(pcm) % stride)
    if usable <= 0:
        return b""
    if sample_rate == VC_SAMPLE_RATE and ch == 1 and usable == len(pcm):
        return pcm
    if not HAS_NUMPY:
        arr = array.array("h")
        arr.frombytes(pcm[:usable])
        if sys.byteorder != "little":
            arr.byteswap()
        f = [s / 32768.0 for s in arr]
        if ch == 2:
            f = [0.5 * (f[i] + f[i + 1]) for i in range(0, len(f) - 1, 2)]
        if sample_rate != VC_SAMPLE_RATE:
            f = resample_mono_float(f, sample_rate, VC_SAMPLE_RATE)
        out = array.array("h", (max(-32768, min(32767, int(round(v * 32767.0)))) for v in f))
        if sys.byteorder != "little":
            out.byteswap()
        return out.tobytes()
    f = np.frombuffer(pcm[:usable], dtype="<i2").astype(np.float32) * (1.0 / 32768.0)
    if ch == 2:
        f = 0.5 * (f[0::2] + f[1::2])
    if sample_rate != VC_SAMPLE_RATE:
        f = resample_mono_float(f, sample_rate, VC_SAMPLE_RATE)
    np.clip(f, -1.0, 1.0, out=f)
    return (f * 32767.0).astype("<i2").tobytes()


def apply_pcm16_ramp(
    pcm16: bytes,
    start_gain: float,
    end_gain: float,
    ramp_samples: int | None = None,
    reverse: bool = False,
) -> bytes:
    usable = len(pcm16) - (len(pcm16) % 2)
    if usable <= 0:
        return pcm16
    if not HAS_NUMPY:
        arr = array.array("h")
        arr.frombytes(pcm16[:usable])
        if sys.byteorder != "little":
            arr.byteswap()
        if reverse:
            arr.reverse()
        n = len(arr)
        limit = n if ramp_samples is None else max(1, min(n, int(ramp_samples)))
        for i in range(limit):
            g = float(end_gain) if limit <= 1 else float(start_gain) + (float(end_gain) - float(start_gain)) * (i / (limit - 1))
            arr[i] = max(-32768, min(32767, int(round(arr[i] * g))))
        if sys.byteorder != "little":
            arr.byteswap()
        return arr.tobytes()
    arr = np.frombuffer(pcm16[:usable], dtype="<i2").astype(np.float32).copy()
    if reverse:
        arr = arr[::-1]
    n = arr.size
    limit = n if ramp_samples is None else max(1, min(n, int(ramp_samples)))
    ramp = np.ones(n, dtype=np.float32)
    if limit == 1:
        ramp[0] = float(end_gain)
    else:
        ramp[:limit] = np.linspace(float(start_gain), float(end_gain), num=limit, dtype=np.float32)
    arr *= ramp
    np.clip(arr, -32768.0, 32767.0, out=arr)
    return arr.astype("<i2").tobytes()


class PeerJitterBuffer:
    """Per-peer 10 ms jitter cushion with startup prefill, smooth fade-in, and reversed-taper PLC."""

    def __init__(self, prebuffer_frames: int = 4, max_frames: int = 24):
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
        if len(pcm16) > VC_FRAME_BYTES and (len(pcm16) % VC_FRAME_BYTES == 0):
            for off in range(0, len(pcm16), VC_FRAME_BYTES):
                self._push_one(pcm16[off:off + VC_FRAME_BYTES], t)
            return
        self._push_one(pcm16, t)

    def _push_one(self, frame: bytes, t: float):
        if len(frame) < VC_FRAME_BYTES:
            frame = frame.ljust(VC_FRAME_BYTES, b"\x00")
        elif len(frame) > VC_FRAME_BYTES:
            frame = frame[:VC_FRAME_BYTES]
        target_trim = min(self.max_frames - 4, max(self.prebuffer_frames + 4, 12))
        while len(self.queue) >= self.max_frames:
            self.queue.popleft()
        if len(self.queue) > target_trim and len(self.queue) > self.prebuffer_frames + 8:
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
            elif self.queue and self.last_push_at > 0.0 and (t - self.last_push_at) >= 0.065:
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
            return apply_pcm16_ramp(self.last_frame, 0.78, 0.22, reverse=True)
        if self.miss_streak == 2 and self.last_frame:
            return apply_pcm16_ramp(self.last_frame, 0.22, 0.0, reverse=False)
        self.primed = False
        self.last_frame = b""
        return None


def mix_pcm16_weighted(frames_with_gains: list[tuple[bytes, float]]):
    """Mix weighted PCM16 10ms frames into normalized float32 mono buffer (-1..1). Returns (buffer, db)."""
    if not HAS_NUMPY:
        acc = [0.0] * VC_FRAME_SAMPLES
        active = False
        for raw, gain in frames_with_gains:
            if gain <= 0.001:
                continue
            usable = len(raw) - (len(raw) % 2)
            if usable <= 0:
                continue
            arr = array.array("h")
            arr.frombytes(raw[:usable])
            if sys.byteorder != "little":
                arr.byteswap()
            scale = float(gain) / 32768.0
            n = min(VC_FRAME_SAMPLES, len(arr))
            for i in range(n):
                acc[i] += arr[i] * scale
            if n > 0:
                active = True
        if not active:
            return acc, -60.0
        peak = max(abs(x) for x in acc)
        if peak > 1.0:
            s = 0.98 / peak
            acc = [x * s for x in acc]
        rms = math.sqrt(sum(x * x for x in acc) / VC_FRAME_SAMPLES)
        db = -60.0 if rms <= 1e-5 else max(-60.0, min(0.0, 20.0 * math.log10(rms)))
        return acc, db
    if not frames_with_gains:
        return np.zeros(VC_FRAME_SAMPLES, dtype=np.float32), -60.0
    acc = np.zeros(VC_FRAME_SAMPLES, dtype=np.float32)
    active = False
    for raw, gain in frames_with_gains:
        if gain <= 0.001:
            continue
        usable = len(raw) - (len(raw) % 2)
        if usable <= 0:
            continue
        f = np.frombuffer(raw[:usable], dtype="<i2").astype(np.float32) * (float(gain) / 32768.0)
        n = min(VC_FRAME_SAMPLES, f.size)
        if n > 0:
            acc[:n] += f[:n]
            active = True
    if not active:
        return acc, -60.0
    peak = float(np.max(np.abs(acc)))
    if peak > 1.0:
        acc *= (0.98 / peak)
    rms = float(np.sqrt(np.mean(acc * acc)))
    db = -60.0 if rms <= 1e-5 else max(-60.0, min(0.0, 20.0 * math.log10(rms)))
    return acc, db


# ---------------------------------------------------------------------------
# Discovery & Data Snapshots
# ---------------------------------------------------------------------------

@dataclass
class DiscoveredRoom:
    room_id: str
    room_name: str
    has_password: bool
    is_visible: bool
    nonce: str
    host_name: str
    host_device: str
    host_platform: str
    host_ip: str
    port: int
    peer_count: int = 1
    rtt_ms: int = 0
    proto_version: int = 1
    kdf_salt: str = ""
    kdf_iter: int = VC_KDF_ITERATIONS


@dataclass
class VoiceChatPeer:
    peer_id: int
    nickname: str
    device_model: str
    platform: str
    ip: str = ""
    is_host: bool = False
    is_self: bool = False
    talking: bool = True
    muted: bool = False
    active_speaker: bool = False
    level_db: float = -60.0
    locally_muted: bool = False
    local_volume: float = 1.0


@dataclass
class VoiceChatStateSnapshot:
    in_room: bool = False
    connecting: bool = False
    scanning: bool = False
    role: str = "client"  # "host" | "client"
    room_id: str = ""
    room_name: str = ""
    has_password: bool = False
    visible: bool = True
    host_ip: str = ""
    port: int = DEFAULT_VC_PORT
    self_peer_id: int = 0
    nickname: str = ""
    device_model: str = ""
    platform: str = "linux"
    muted: bool = False
    deafened: bool = False
    mic_gain: float = 1.0
    mic_db: float = -60.0
    speaker_db: float = -60.0
    elapsed_seconds: int = 0
    status_text: str = "Ready to host or join a Voice Chat room."
    error_text: str = ""
    scan_status: str = ""
    active_speaker_name: str = ""
    mic_backend: str = ""
    speaker_backend: str = ""
    nearby_rooms: list[DiscoveredRoom] = field(default_factory=list)
    peers: list[VoiceChatPeer] = field(default_factory=list)


def _probe_targets(netinfo, explicit_host: str = "") -> tuple[list[str], list[tuple[str, int]]]:
    clean = str(explicit_host or "").strip()
    if clean:
        return [clean], []
    targets: list[str] = []
    seen: set[str] = set()

    def add(ip: str):
        if ip and ip not in seen:
            seen.add(ip)
            targets.append(ip)

    add("255.255.255.255")
    if netinfo is not None:
        for _local_ip, bcast in netinfo.broadcast_targets():
            add(bcast)
    for ip in USB_TETHER_CANDIDATES:
        add(ip)
    add("127.0.0.1")

    sweeps: list[tuple[str, int]] = []
    seen_prefix: set[str] = set()
    if netinfo is not None:
        for iface in netinfo.get():
            if iface.category == "Virtual":
                continue
            parts = str(iface.ip).split(".")
            if len(parts) == 4:
                prefix = ".".join(parts[:3])
                try:
                    self_host = int(parts[3])
                except ValueError:
                    self_host = -1
                if prefix not in seen_prefix:
                    seen_prefix.add(prefix)
                    sweeps.append((prefix, self_host))
    return targets, sweeps


def discover_rooms(
    port: int = DEFAULT_VC_PORT,
    timeout: float = 1.1,
    room_name_filter: str = "",
    explicit_host: str = "",
    netinfo=None,
) -> list[DiscoveredRoom]:
    """Broadcast & sweep LAN/USB subnets for PhoneMic Voice Chat rooms."""
    targets, sweeps = _probe_targets(netinfo, explicit_host)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.settimeout(0.15)
    req = encode_ctrl_packet(
        VC_MAGIC_DISCOVER,
        {"room_name": room_name_filter.strip(), "nonce_req": secrets.token_hex(4)},
    )
    started = time.monotonic()

    def blast(dsts):
        for dst in dsts:
            try:
                sock.sendto(req, (dst, int(port)))
            except OSError:
                pass

    blast(targets)
    found: dict[tuple[str, int, str], DiscoveredRoom] = {}
    last_blast = started
    swept = False
    try:
        while time.monotonic() - started < timeout:
            now = time.monotonic()
            if not found and not swept and (now - started) >= 0.32 and sweeps:
                swept = True
                for prefix, my_host in sweeps:
                    for host_num in range(1, 255):
                        if time.monotonic() - started >= timeout:
                            break
                        if host_num == my_host:
                            continue
                        try:
                            sock.sendto(req, (f"{prefix}.{host_num}", int(port)))
                        except OSError:
                            pass
                        if host_num % 48 == 0:
                            time.sleep(0.002)
            elif now - last_blast >= 0.42:
                blast(targets)
                last_blast = now

            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            parsed = decode_ctrl_packet(data)
            if not parsed or parsed[0] != VC_MAGIC_ROOM_INFO:
                continue
            payload = parsed[1]
            r_name = str(payload.get("room_name") or "").strip()
            if not r_name:
                continue
            r_id = str(payload.get("room_id") or r_name).strip() or r_name
            host_dev = str(payload.get("host_device") or "")
            host_plat = normalize_platform_id(str(payload.get("host_platform") or ""), host_dev)
            key = (addr[0], addr[1], r_id)
            found[key] = DiscoveredRoom(
                room_id=r_id,
                room_name=r_name,
                has_password=bool(payload.get("has_password", False)),
                is_visible=bool(payload.get("is_visible", True)),
                nonce=str(payload.get("nonce") or ""),
                host_name=str(payload.get("host_name") or addr[0]),
                host_device=host_dev,
                host_platform=host_plat,
                host_ip=addr[0],
                port=addr[1],
                peer_count=max(1, _safe_int(payload.get("peer_count", 1), 1)),
                rtt_ms=max(1, int(round((time.monotonic() - started) * 1000.0))),
                proto_version=max(1, _safe_int(payload.get("v", 1), 1)),
                kdf_salt=str(payload.get("kdf_salt") or ""),
                kdf_iter=max(1000, min(100000, _safe_int(payload.get("kdf_iter", VC_KDF_ITERATIONS), VC_KDF_ITERATIONS))),
            )
    finally:
        sock.close()
    return sorted(found.values(), key=lambda r: (r.rtt_ms, r.room_name.lower()))


# ---------------------------------------------------------------------------
# Cross-Platform Audio Capture & Playback I/O (Windows + Linux + Fake-SD Safe)
# ---------------------------------------------------------------------------

def list_input_devices(sd_module) -> list[system.AudioDevice]:
    """List microphone / input devices cleanly, ranked by host API."""
    if sd_module is None:
        return []
    try:
        devices = sd_module.query_devices()
        apis = sd_module.query_hostapis()
    except Exception:
        return []
    out: list[system.AudioDevice] = []
    for idx, d in enumerate(devices):
        if int(d.get("max_input_channels", 0) or 0) <= 0:
            continue
        try:
            api = apis[d["hostapi"]]
        except Exception:
            api = {"name": "?", "default_input_device": -1}
        api_name = api.get("name", "?")
        if "wdm" in api_name.lower():
            continue
        out.append(
            system.AudioDevice(
                index=idx,
                name=d.get("name", f"Mic {idx}"),
                api=api_name,
                channels=int(d.get("max_input_channels", 1) or 1),
                default_sr=float(d.get("default_samplerate", 48000) or 48000),
                is_default=(api.get("default_input_device", -1) == idx),
            )
        )
    out.sort(key=lambda dev: (system._api_rank(dev.api), 0 if dev.is_default else 1, dev.name.lower()))
    return out


def list_playback_devices(sd_module) -> list[system.AudioDevice]:
    """List speaker/headphone output devices, keeping physical speakers ahead of virtual mics."""
    devs = system.list_output_devices(sd_module)
    devs.sort(key=lambda d: (1 if d.is_cable else 0, system._api_rank(d.api), 0 if d.is_default else 1, d.name.lower()))
    return devs


def pick_default_input(devs: list[system.AudioDevice], preferred_name: str = "") -> system.AudioDevice | None:
    if not devs:
        return None
    if preferred_name:
        m = system.find_device(devs, preferred_name)
        if m is not None:
            return m
    non_cable = [d for d in devs if not d.is_cable and "cable output" not in d.name.lower() and "phonemic" not in d.name.lower()]
    pool = non_cable or devs
    for d in pool:
        if d.is_default:
            return d
    return pool[0]


def pick_default_speaker(devs: list[system.AudioDevice], preferred_name: str = "") -> system.AudioDevice | None:
    if not devs:
        return None
    if preferred_name:
        m = system.find_device(devs, preferred_name)
        if m is not None:
            return m
    non_cable = [d for d in devs if not d.is_cable]
    pool = non_cable or devs
    for d in pool:
        if d.is_default:
            return d
    return pool[0]


class _FloatPlayRing:
    """Thread-safe float32 mono ring buffer feeding PortAudio output callbacks."""

    def __init__(self, cap_samples: int = VC_SAMPLE_RATE * 2):
        self._buf = np.zeros(cap_samples, dtype=np.float32) if HAS_NUMPY else [0.0] * cap_samples
        self._cap = cap_samples
        self._r = 0
        self._w = 0
        self._used = 0
        self._lock = threading.Lock()

    def clear(self):
        with self._lock:
            self._r = self._w = self._used = 0

    def write(self, mono_16k, hw_rate: int):
        data = resample_mono_float(mono_16k, VC_SAMPLE_RATE, hw_rate) if hw_rate != VC_SAMPLE_RATE else mono_16k
        n = data.size if HAS_NUMPY else len(data)
        if n <= 0:
            return
        with self._lock:
            if n >= self._cap:
                data = data[-self._cap:]
                n = data.size if HAS_NUMPY else len(data)
                self._r = self._w = self._used = 0
            overflow = (self._used + n) - self._cap
            if overflow > 0:
                self._r = (self._r + overflow) % self._cap
                self._used -= overflow
            first = min(n, self._cap - self._w)
            self._buf[self._w:self._w + first] = data[:first]
            if n > first:
                self._buf[:n - first] = data[first:]
            self._w = (self._w + n) % self._cap
            self._used += n

    def read(self, n: int):
        out = np.zeros(n, dtype=np.float32) if HAS_NUMPY else [0.0] * n
        with self._lock:
            take = min(n, self._used)
            if take > 0:
                first = min(take, self._cap - self._r)
                out[:first] = self._buf[self._r:self._r + first]
                if take > first:
                    out[first:take] = self._buf[:take - first]
                self._r = (self._r + take) % self._cap
                self._used -= take
        return out


class VoiceChatAudioIO:
    """Manages full-duplex local microphone capture and mixed speaker playback on PC."""

    def __init__(self, sd_module=None, log=None):
        self.sd = sd_module
        self.log = log
        self._in_stream = None
        self._out_stream = None
        self._play_ring = _FloatPlayRing(cap_samples=48000)
        self._lock = threading.Lock()
        self._mic_acc = np.zeros(0, dtype=np.float32) if HAS_NUMPY else []
        self._in_hw_rate = VC_SAMPLE_RATE
        self._out_hw_rate = VC_SAMPLE_RATE
        self._out_channels = 1
        self._on_mic_frame = None
        self._mic_gain = 1.0
        self._mic_muted = False
        self._deafened = False
        self.mic_backend = ""
        self.speaker_backend = ""

    def set_controls(self, mic_gain: float, mic_muted: bool, deafened: bool):
        self._mic_gain = max(0.25, min(3.0, float(mic_gain)))
        self._mic_muted = bool(mic_muted)
        self._deafened = bool(deafened)
        if self._deafened:
            self._play_ring.clear()

    def start(self, mic_dev: system.AudioDevice | None, out_dev: system.AudioDevice | None, on_mic_frame):
        self.stop()
        self._on_mic_frame = on_mic_frame
        self._mic_acc = np.zeros(0, dtype=np.float32) if HAS_NUMPY else []
        self._play_ring.clear()

        if self.sd is None or not HAS_NUMPY:
            self.mic_backend = "None (no audio driver)"
            self.speaker_backend = "None (no audio driver)"
            return

        self._open_output(out_dev)
        self._open_input(mic_dev)

    def _candidate_rates(self, dev: system.AudioDevice | None) -> list[int]:
        rates = [VC_SAMPLE_RATE]
        if dev is not None and dev.default_sr > 0:
            rates.append(int(round(dev.default_sr)))
        rates.extend([48000, 44100])
        seen = set()
        out = []
        for r in rates:
            if r > 0 and r not in seen:
                seen.add(r)
                out.append(r)
        return out

    def _open_output(self, dev: system.AudioDevice | None):
        if dev is None or not hasattr(self.sd, "OutputStream"):
            self.speaker_backend = "Unavailable"
            return
        ch = 2 if dev.channels >= 2 else 1
        self._play_ring = _FloatPlayRing(cap_samples=int(max(48000, (dev.default_sr or 48000) * 1.5)))

        def _out_cb(outdata, frames, _tinfo, _status):
            if self._deafened:
                outdata.fill(0.0)
                return
            mono = self._play_ring.read(frames)
            if ch == 1:
                outdata[:, 0] = mono
            else:
                outdata[:, 0] = mono
                outdata[:, 1] = mono

        for rate in self._candidate_rates(dev):
            bs = max(64, int(round(rate * 0.010)))
            kw = dict(
                samplerate=rate,
                channels=ch,
                dtype="float32",
                blocksize=bs,
                latency="low",
                device=dev.index,
                callback=_out_cb,
            )
            try:
                old_pw = os.environ.get("PIPEWIRE_NODE")
                old_ps = os.environ.get("PULSE_SINK")
                if system.IS_LINUX and dev.sink_name:
                    os.environ["PIPEWIRE_NODE"] = dev.sink_name
                    os.environ["PULSE_SINK"] = dev.sink_name
                self._out_hw_rate = rate
                self._out_channels = ch
                try:
                    st = self.sd.OutputStream(**kw)
                    st.start()
                finally:
                    if system.IS_LINUX and dev.sink_name:
                        if old_pw is None:
                            os.environ.pop("PIPEWIRE_NODE", None)
                        else:
                            os.environ["PIPEWIRE_NODE"] = old_pw
                        if old_ps is None:
                            os.environ.pop("PULSE_SINK", None)
                        else:
                            os.environ["PULSE_SINK"] = old_ps
                self._out_stream = st
                self.speaker_backend = f"{dev.name} ({rate // 1000}k)"
                return
            except Exception:
                continue
        self.speaker_backend = "Open failed"

    def _open_input(self, dev: system.AudioDevice | None):
        if dev is None or not hasattr(self.sd, "InputStream"):
            self.mic_backend = "Muted / headless" if self.sd is not None else "Unavailable"
            return

        def _in_cb(indata, frames, _tinfo, _status):
            if self._mic_muted:
                self._mic_acc = np.zeros(0, dtype=np.float32)
                return
            if indata is None or frames <= 0:
                return
            mono = indata[:, 0].astype(np.float32, copy=False) if indata.ndim > 1 else indata.astype(np.float32, copy=False)
            self._mic_acc = np.concatenate((self._mic_acc, mono)) if self._mic_acc.size else mono.copy()
            step = max(80, int(round(self._in_hw_rate * 0.010)))
            while self._mic_acc.size >= step:
                chunk = self._mic_acc[:step]
                self._mic_acc = self._mic_acc[step:]
                res = resample_mono_float(chunk, self._in_hw_rate, VC_SAMPLE_RATE) if self._in_hw_rate != VC_SAMPLE_RATE else chunk
                if res.size < VC_FRAME_SAMPLES:
                    padded = np.zeros(VC_FRAME_SAMPLES, dtype=np.float32)
                    padded[:res.size] = res
                    res = padded
                elif res.size > VC_FRAME_SAMPLES:
                    res = res[:VC_FRAME_SAMPLES]
                gain = self._mic_gain
                if gain != 1.0:
                    res = res * np.float32(gain)
                np.clip(res, -1.0, 1.0, out=res)
                rms = float(np.sqrt(np.mean(res * res)))
                db = -60.0 if rms <= 1e-5 else max(-60.0, min(0.0, 20.0 * math.log10(rms)))
                pcm16 = (res * 32767.0).astype("<i2").tobytes()
                cb = self._on_mic_frame
                if cb is not None:
                    cb(pcm16, db)

        for rate in self._candidate_rates(dev):
            bs = max(64, int(round(rate * 0.010)))
            try:
                self._in_hw_rate = rate
                st = self.sd.InputStream(
                    samplerate=rate,
                    channels=1,
                    dtype="float32",
                    blocksize=bs,
                    latency="low",
                    device=dev.index,
                    callback=_in_cb,
                )
                st.start()
                self._in_stream = st
                self.mic_backend = f"{dev.name} ({rate // 1000}k)"
                return
            except Exception:
                continue
        self.mic_backend = "Mic open failed"

    def write_playback_frame(self, mono_16k: np.ndarray):
        if not self._deafened and self._out_stream is not None:
            self._play_ring.write(mono_16k, self._out_hw_rate)

    def stop(self):
        for attr in ("_in_stream", "_out_stream"):
            st = getattr(self, attr, None)
            setattr(self, attr, None)
            if st is not None:
                try:
                    st.stop()
                except Exception:
                    pass
                try:
                    st.close()
                except Exception:
                    pass
        self._play_ring.clear()
        self._on_mic_frame = None


# ---------------------------------------------------------------------------
# VoiceChatManager (Persistent Session Controller Owned by Receiver / App)
# ---------------------------------------------------------------------------

@dataclass
class _PeerRecord:
    peer_id: int
    nickname: str
    device_model: str
    platform: str
    ip: str
    addr: tuple[str, int] | None = None
    is_host: bool = False
    talking: bool = True
    muted: bool = False
    last_seen: float = field(default_factory=time.monotonic)
    last_audio_at: float = 0.0
    level_db: float = -60.0
    proto_version: int = 1
    last_ctrl_seq: int = 0


class VoiceChatManager:
    """Manages LAN discovery, room hosting, joining, mixing, and peer control on PC."""

    def __init__(self, config, netinfo=None, sd_module=None, log=None):
        self.cfg = config
        self.netinfo = netinfo
        self.sd = sd_module
        self.log = log
        self._audio = VoiceChatAudioIO(sd_module=sd_module, log=log)

        vc_cfg = self.cfg.data.setdefault("voicechat", {})
        self._platform_id = current_platform_id()
        self._device_model = default_device_label()
        self._nickname = str(vc_cfg.get("nickname") or "").strip()[:28] or default_nickname()
        if not vc_cfg.get("nickname"):
            vc_cfg["nickname"] = self._nickname

        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._sync_wake = threading.Event()
        self._threads: list[threading.Thread] = []
        self._sock: socket.socket | None = None

        self._in_room = False
        self._connecting = False
        self._scanning = False
        self._role = "client"
        self._room_id = ""
        self._room_name = str(vc_cfg.get("room_name") or "room-1")[:32]
        self._password = ""
        self._visible = bool(vc_cfg.get("visible", True))
        self._host_ip = ""
        self._host_addr: tuple[str, int] | None = None
        self._port = int(vc_cfg.get("port", DEFAULT_VC_PORT) or DEFAULT_VC_PORT)
        self._self_peer_id = 0
        self._room_token = b""
        self._kdf_salt = ""
        self._master_key = b""
        self._session_key = b""
        self._client_proto_version = 1
        self._tx_ctrl_seq = 0
        self._rx_host_ctrl_seq = 0
        self._host_nonce = secrets.token_hex(8)
        self._client_nonces: dict[str, tuple[str, float]] = {}
        self._client_nonce_meta: dict[str, tuple[str, bool, float, int, int]] = {}

        self._muted = False
        self._deafened = False
        self._mic_gain = float(vc_cfg.get("mic_gain", 1.0) or 1.0)
        self._mic_db = -60.0
        self._last_mic_audio_at = 0.0
        self._speaker_db = -60.0
        self._started_at = 0.0
        self._tx_seq = 0
        self._status_text = "Host a room or join an existing LAN room."
        self._error_text = ""
        self._scan_status = ""
        self._nearby_rooms: list[DiscoveredRoom] = []

        self._peers: dict[int, _PeerRecord] = {}
        self._remote_peers: list[VoiceChatPeer] = []
        self._remote_active_name = ""
        self._last_active_peer_id = 0
        self._rx_buffers: dict[int, PeerJitterBuffer] = {}
        self._peer_controls: dict[int, tuple[bool, float]] = {}  # peer_id -> (locally_muted, volume)
        self._peer_prev_volumes: dict[int, float] = {}

    def mic_meter_state(self) -> tuple[bool, bool, float]:
        with self._lock:
            return self._in_room, self._muted, self._mic_db

    def clear_error(self):
        with self._lock:
            self._error_text = ""

    # ---- Device Enumeration --------------------------------------------------

    def list_mic_devices(self) -> list[system.AudioDevice]:
        return list_input_devices(self.sd)

    def list_speaker_devices(self) -> list[system.AudioDevice]:
        return list_playback_devices(self.sd)

    def current_devices(self) -> tuple[system.AudioDevice | None, system.AudioDevice | None]:
        vc_cfg = self.cfg.data.get("voicechat", {})
        mics = self.list_mic_devices()
        spks = self.list_speaker_devices()
        mic = pick_default_input(mics, vc_cfg.get("mic_device_name", ""))
        spk = pick_default_speaker(spks, vc_cfg.get("out_device_name", ""))
        return mic, spk

    def set_devices(self, mic_name: str | None = None, speaker_name: str | None = None):
        vc_cfg = self.cfg.data.setdefault("voicechat", {})
        if mic_name is not None:
            vc_cfg["mic_device_name"] = str(mic_name)
        if speaker_name is not None:
            vc_cfg["out_device_name"] = str(speaker_name)
        self.cfg.save_soon()
        if self._in_room:
            mic_dev, spk_dev = self.current_devices()
            self._audio.start(mic_dev, spk_dev, self._on_local_mic_frame)
            self._audio.set_controls(self._mic_gain, self._muted, self._deafened)

    # ---- Settings & Live Controls -------------------------------------------

    def set_nickname(self, nickname: str):
        clean = str(nickname or "").strip()[:28]
        if not clean:
            clean = default_nickname()
        with self._lock:
            self._nickname = clean
            self.cfg.data.setdefault("voicechat", {})["nickname"] = clean
            self.cfg.save_soon()
            if self._role == "host" and self._self_peer_id in self._peers:
                self._peers[self._self_peer_id].nickname = clean
        self._sync_wake.set()

    def set_mic_gain(self, gain: float):
        g = max(0.25, min(3.0, float(gain)))
        with self._lock:
            self._mic_gain = g
            self.cfg.data.setdefault("voicechat", {})["mic_gain"] = g
            self.cfg.save_soon()
            self._audio.set_controls(self._mic_gain, self._muted, self._deafened)

    def toggle_mute(self) -> bool:
        with self._lock:
            self._muted = not self._muted
            if self._muted:
                self._mic_db = -60.0
                self._last_mic_audio_at = 0.0
            if self._role == "host" and self._self_peer_id in self._peers:
                self._peers[self._self_peer_id].muted = self._muted
                self._peers[self._self_peer_id].talking = not self._muted
            self._audio.set_controls(self._mic_gain, self._muted, self._deafened)
            res = self._muted
        self._sync_wake.set()
        return res

    def toggle_deafen(self) -> bool:
        with self._lock:
            self._deafened = not self._deafened
            if self._deafened:
                self._speaker_db = -60.0
            self._audio.set_controls(self._mic_gain, self._muted, self._deafened)
            return self._deafened

    def set_room_visible(self, visible: bool):
        with self._lock:
            flag = bool(visible)
            if self._in_room and self._role == "host":
                self._visible = flag
            self.cfg.data.setdefault("voicechat", {})["visible"] = flag
            self.cfg.save_soon()
        self._sync_wake.set()

    def set_peer_muted(self, peer_id: int, muted: bool | None = None):
        with self._lock:
            cur_muted, cur_vol = self._peer_controls.get(peer_id, (False, 1.0))
            nxt_muted = (not cur_muted) if muted is None else bool(muted)
            if not nxt_muted and cur_vol <= 0.001:
                restored = self._peer_prev_volumes.pop(peer_id, 1.0)
                cur_vol = restored if restored > 0.001 else 1.0
            self._peer_controls[peer_id] = (nxt_muted, cur_vol)

    def set_peer_volume(self, peer_id: int, volume: float):
        vol = max(0.0, min(1.0, float(volume)))
        with self._lock:
            _cur_muted, cur_vol = self._peer_controls.get(peer_id, (False, 1.0))
            if vol <= 0.001:
                if cur_vol > 0.001:
                    self._peer_prev_volumes[peer_id] = cur_vol
                self._peer_controls[peer_id] = (True, 0.0)
            else:
                self._peer_prev_volumes[peer_id] = vol
                self._peer_controls[peer_id] = (False, vol)

    def kick_peer(self, peer_id: int, reason: str = "Removed from room by host.") -> bool:
        with self._lock:
            if not self._in_room or self._role != "host" or peer_id == self._self_peer_id:
                return False
            removed = self._peers.pop(peer_id, None)
            self._rx_buffers.pop(peer_id, None)
            if removed is None:
                return False
            addr = removed.addr
            sock = self._sock
            room_id = self._room_id
            skey = self._session_key
            target_v2 = removed.proto_version >= 2 and bool(skey)
            self._tx_ctrl_seq += 1
            cseq = self._tx_ctrl_seq
        if sock is not None and addr is not None:
            payload = {"reason": reason, "kicked": True, "peer_id": peer_id, "room_id": room_id}
            if target_v2:
                payload["cseq"] = cseq
                pkt = sign_ctrl_payload(
                    VC_MAGIC_LEAVE,
                    payload,
                    skey,
                    canonical_pmvl_host(room_id, cseq, peer_id, True, reason),
                )
            else:
                pkt = encode_ctrl_packet(VC_MAGIC_LEAVE, payload)
            for _ in range(2):
                try:
                    sock.sendto(pkt, addr)
                except OSError:
                    pass
        self._sync_wake.set()
        return True

    # ---- Discovery -----------------------------------------------------------

    def scan_rooms_async(self, port: int = DEFAULT_VC_PORT, explicit_host: str = ""):
        with self._lock:
            if self._scanning:
                return
            self._scanning = True
            self._scan_status = "Scanning Wi-Fi & USB subnets for visible rooms..."
            self._error_text = ""

        def work():
            try:
                rooms = discover_rooms(
                    port=int(port),
                    timeout=1.0,
                    explicit_host=explicit_host,
                    netinfo=self.netinfo,
                )
                with self._lock:
                    self._nearby_rooms = rooms
                    self._scan_status = (
                        f"Found {len(rooms)} visible room{'s' if len(rooms) != 1 else ''}."
                        if rooms
                        else "No visible rooms answered on LAN."
                    )
            except Exception as exc:
                with self._lock:
                    self._scan_status = f"Scan error: {exc}"
            finally:
                with self._lock:
                    self._scanning = False

        threading.Thread(target=work, name="PM-VC-Scan", daemon=True).start()

    # ---- Create / Join / Leave Room -----------------------------------------

    def _pick_local_ip(self) -> str:
        if self.netinfo is not None:
            return self.netinfo.best_ip()
        return "127.0.0.1"

    def create_room(self, room_name: str, password: str = "", visible: bool = True, port: int = DEFAULT_VC_PORT) -> tuple[bool, str]:
        self.leave_room()
        clean_name = str(room_name or "").strip()[:32] or "room-1"
        clean_pw = str(password or "")[:48]
        p = max(1, min(65535, int(port or DEFAULT_VC_PORT)))

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            sock.bind(("0.0.0.0", p))
        except OSError as exc:
            sock.close()
            msg = f"Cannot host on UDP port {p}: {exc}"
            with self._lock:
                self._error_text = msg
            return False, msg
        sock.settimeout(0.25)

        local_ip = self._pick_local_ip()
        room_id = f"vc-{secrets.token_hex(4)}"
        token = secrets.token_bytes(8)
        kdf_salt = secrets.token_hex(8)
        master_key = derive_vc_master_key(clean_name, clean_pw, kdf_salt, VC_KDF_ITERATIONS)
        session_key = derive_vc_session_key(master_key, token)

        with self._lock:
            self._stop_event.clear()
            self._sync_wake.clear()
            self._sock = sock
            self._role = "host"
            self._room_id = room_id
            self._room_name = clean_name
            self._password = clean_pw
            self._visible = bool(visible)
            self._host_ip = local_ip
            self._host_addr = (local_ip, p)
            self._port = p
            self._self_peer_id = 1
            self._room_token = token
            self._kdf_salt = kdf_salt
            self._master_key = master_key
            self._session_key = session_key
            self._client_proto_version = VC_PROTO_VERSION
            self._tx_ctrl_seq = 0
            self._rx_host_ctrl_seq = 0
            self._host_nonce = secrets.token_hex(8)
            self._client_nonces.clear()
            self._client_nonce_meta.clear()
            self._peers.clear()
            self._remote_peers.clear()
            self._remote_active_name = ""
            self._last_active_peer_id = 0
            self._rx_buffers.clear()
            self._peer_controls.clear()
            self._peer_prev_volumes.clear()
            self._muted = False
            self._deafened = False
            self._mic_db = -60.0
            self._speaker_db = -60.0
            self._started_at = time.monotonic()
            self._error_text = ""
            self._in_room = True
            self._status_text = (
                f"Hosting visible room '{clean_name}' on {local_ip}:{p}"
                if self._visible
                else f"Hosting hidden room '{clean_name}' on {local_ip}:{p}"
            )
            self._peers[1] = _PeerRecord(
                peer_id=1,
                nickname=self._nickname,
                device_model=self._device_model,
                platform=self._platform_id,
                ip=local_ip,
                addr=None,
                is_host=True,
                talking=True,
                muted=False,
            )
            self.cfg.data.setdefault("voicechat", {}).update({
                "room_name": clean_name,
                "port": p,
                "visible": bool(visible),
            })
            self.cfg.save_soon()

        mic_dev, spk_dev = self.current_devices()
        self._audio.start(mic_dev, spk_dev, self._on_local_mic_frame)
        self._audio.set_controls(self._mic_gain, self._muted, self._deafened)
        self._start_worker_threads()
        return True, self._status_text

    def join_room_async(
        self,
        room_name: str,
        password: str = "",
        explicit_host: str = "",
        port: int = DEFAULT_VC_PORT,
        target_room: DiscoveredRoom | None = None,
    ):
        with self._lock:
            if self._connecting:
                return
            self._connecting = True
            self._error_text = ""
            self._status_text = f"Joining '{room_name}'..."

        def work():
            try:
                self.join_room(
                    room_name=room_name,
                    password=password,
                    explicit_host=explicit_host,
                    port=port,
                    target_room=target_room,
                )
            except Exception as exc:
                with self._lock:
                    self._error_text = f"Connection error: {exc}"
            finally:
                with self._lock:
                    self._connecting = False

        threading.Thread(target=work, name="PM-VC-Join", daemon=True).start()

    def join_room(
        self,
        room_name: str,
        password: str = "",
        explicit_host: str = "",
        port: int = DEFAULT_VC_PORT,
        target_room: DiscoveredRoom | None = None,
    ) -> tuple[bool, str]:
        self.leave_room()
        clean_name = str(room_name or "").strip()[:32]
        if not clean_name and target_room is None:
            msg = "Please enter a room name to join."
            with self._lock:
                self._connecting = False
                self._error_text = msg
            return False, msg

        p = target_room.port if target_room is not None else max(1, min(65535, int(port or DEFAULT_VC_PORT)))
        resolved = target_room
        if resolved is None:
            hits = discover_rooms(
                port=p,
                timeout=1.1,
                room_name_filter=clean_name,
                explicit_host=explicit_host,
                netinfo=self.netinfo,
            )
            resolved = next((r for r in hits if r.room_name == clean_name), None) or next(
                (r for r in hits if r.room_name.lower() == clean_name.lower()), None
            )
        if resolved is None:
            msg = (
                f"No room named '{clean_name}' answered at {explicit_host.strip()}:{p}."
                if explicit_host.strip()
                else f"Could not find room '{clean_name}' on LAN. Enter Host IP if needed."
            )
            with self._lock:
                self._connecting = False
                self._error_text = msg
                self._status_text = msg
            return False, msg

        if resolved.has_password and not password:
            msg = "This room requires a password."
            with self._lock:
                self._connecting = False
                self._error_text = msg
            return False, msg

        self_pid = secrets.randbits(31) or 2
        if self_pid <= 1:
            self_pid = 2

        def _build_join_packet(nonce_val: str, salt_val: str, iters_val: int, proto_ver: int) -> tuple[bytes, bytes]:
            if proto_ver >= 2 and salt_val:
                mk = derive_vc_master_key(resolved.room_name, password, salt_val, iters_val)
                p2 = make_password_proof_v2(mk, resolved.room_name, nonce_val)
                pkt = encode_ctrl_packet(
                    VC_MAGIC_JOIN,
                    {
                        "v": VC_PROTO_VERSION,
                        "room_name": resolved.room_name,
                        "nonce": nonce_val,
                        "proof_v2": p2,
                        "peer_id": self_pid,
                        "nickname": self._nickname,
                        "device_model": self._device_model,
                        "platform": self._platform_id,
                        "mode": "voicechat",
                    },
                )
                return pkt, mk
            p1 = make_password_proof(resolved.room_name, password, nonce_val)
            pkt = encode_ctrl_packet(
                VC_MAGIC_JOIN,
                {
                    "room_name": resolved.room_name,
                    "proof": p1,
                    "peer_id": self_pid,
                    "nickname": self._nickname,
                    "device_model": self._device_model,
                    "platform": self._platform_id,
                    "mode": "voicechat",
                },
            )
            return pkt, b""

        use_v2 = resolved.proto_version >= 2 and bool(resolved.kdf_salt)
        cur_salt = resolved.kdf_salt
        cur_iter = resolved.kdf_iter
        join_pkt, master_key = _build_join_packet(resolved.nonce, cur_salt, cur_iter, 2 if use_v2 else 1)

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("0.0.0.0", 0))
        sock.settimeout(0.35)
        host_addr = (resolved.host_ip, int(resolved.port))

        ack = None
        last_send = 0.0
        retried_challenge = False
        deadline = time.monotonic() + 2.4
        try:
            while time.monotonic() < deadline:
                now = time.monotonic()
                if now - last_send >= 0.7:
                    sock.sendto(join_pkt, host_addr)
                    last_send = now
                try:
                    data, _ = sock.recvfrom(8192)
                except socket.timeout:
                    continue
                parsed = decode_ctrl_packet(data)
                if parsed and parsed[0] == VC_MAGIC_JOIN_ACK:
                    cand = parsed[1]
                    if (
                        not cand.get("ok", False)
                        and bool(cand.get("retry_auth", False))
                        and not retried_challenge
                        and str(cand.get("nonce") or "")
                    ):
                        retried_challenge = True
                        cur_salt = str(cand.get("kdf_salt") or cur_salt)
                        cur_iter = max(1000, min(100000, _safe_int(cand.get("kdf_iter", cur_iter), cur_iter)))
                        join_pkt, master_key = _build_join_packet(str(cand["nonce"]), cur_salt, cur_iter, 2 if cur_salt else 1)
                        sock.sendto(join_pkt, host_addr)
                        last_send = time.monotonic()
                        continue
                    ack = cand
                    break
        except OSError as exc:
            sock.close()
            msg = f"Connection error: {exc}"
            with self._lock:
                self._connecting = False
                self._error_text = msg
            return False, msg

        if ack is None:
            sock.close()
            msg = f"Timed out waiting for host {host_addr[0]}:{host_addr[1]}."
            with self._lock:
                self._connecting = False
                self._error_text = msg
            return False, msg

        if not ack.get("ok", False):
            sock.close()
            msg = str(ack.get("error") or "Host rejected join request.")
            with self._lock:
                self._connecting = False
                self._error_text = msg
            return False, msg

        tok_hex = str(ack.get("room_token") or "")
        try:
            tok_bytes = bytes.fromhex(tok_hex)[:8]
        except ValueError:
            tok_bytes = b""
        if len(tok_bytes) != 8:
            sock.close()
            msg = "Invalid room token received from host."
            with self._lock:
                self._connecting = False
                self._error_text = msg
            return False, msg

        assigned_pid = _safe_int(ack.get("peer_id"), 0)
        if assigned_pid > 1:
            self_pid = assigned_pid

        ack_proto = max(1, _safe_int(ack.get("v", 1), 1))
        session_key = derive_vc_session_key(master_key, tok_bytes) if (ack_proto >= 2 and master_key) else b""

        with self._lock:
            self._stop_event.clear()
            self._sync_wake.clear()
            self._sock = sock
            self._role = "client"
            self._room_id = str(ack.get("room_id") or resolved.room_id)
            self._room_name = str(ack.get("room_name") or resolved.room_name)
            self._password = password
            self._visible = bool(ack.get("is_visible", resolved.is_visible))
            self._host_ip = resolved.host_ip
            self._host_addr = host_addr
            self._port = int(resolved.port)
            self._self_peer_id = self_pid
            self._room_token = tok_bytes
            self._kdf_salt = cur_salt
            self._master_key = master_key
            self._session_key = session_key
            self._client_proto_version = VC_PROTO_VERSION if session_key else 1
            self._tx_ctrl_seq = 0
            self._rx_host_ctrl_seq = 0
            self._peers.clear()
            self._remote_active_name = ""
            self._last_active_peer_id = 0
            self._rx_buffers.clear()
            self._peer_controls.clear()
            self._peer_prev_volumes.clear()
            self._muted = False
            self._deafened = False
            self._mic_db = -60.0
            self._speaker_db = -60.0
            self._started_at = time.monotonic()
            self._connecting = False
            self._in_room = True
            self._error_text = ""
            self._status_text = f"Connected to '{self._room_name}' ({resolved.host_ip}:{resolved.port})"
            self._apply_remote_peers_locked(
                ack.get("peers") or [],
                str(ack.get("active_speaker_name") or ""),
            )
            self.cfg.data.setdefault("voicechat", {}).update({
                "room_name": self._room_name,
                "port": int(resolved.port),
            })
            self.cfg.save_soon()

        mic_dev, spk_dev = self.current_devices()
        self._audio.start(mic_dev, spk_dev, self._on_local_mic_frame)
        self._audio.set_controls(self._mic_gain, self._muted, self._deafened)
        self._start_worker_threads()
        return True, self._status_text

    def leave_room(self, reason: str = ""):
        self._stop_event.set()
        self._sync_wake.set()
        with self._lock:
            sock = self._sock
            self._sock = None
            was_in_room = self._in_room
            was_host = self._role == "host"
            host_addr = self._host_addr
            tok_hex = self._room_token.hex() if self._room_token else ""
            self_pid = self._self_peer_id
            room_id = self._room_id
            skey = self._session_key
            cli_v2 = self._client_proto_version >= 2 and bool(skey)
            self._tx_ctrl_seq += 1
            cseq = self._tx_ctrl_seq
            peer_records = [(p.addr, p.proto_version) for p in self._peers.values() if p.addr is not None]

        if sock is not None:
            try:
                if was_host and peer_records:
                    close_reason = "Host closed the room."
                    base_payload = {"reason": close_reason, "room_id": room_id}
                    pkt_v1 = encode_ctrl_packet(VC_MAGIC_LEAVE, base_payload)
                    pkt_v2 = (
                        sign_ctrl_payload(
                            VC_MAGIC_LEAVE,
                            {**base_payload, "peer_id": 0, "kicked": False, "cseq": cseq},
                            skey,
                            canonical_pmvl_host(room_id, cseq, 0, False, close_reason),
                        )
                        if skey
                        else pkt_v1
                    )
                    for dst, p_ver in peer_records:
                        try:
                            sock.sendto(pkt_v2 if (p_ver >= 2 and skey) else pkt_v1, dst)
                        except OSError:
                            pass
                elif host_addr is not None and tok_hex:
                    if cli_v2:
                        pkt = sign_ctrl_payload(
                            VC_MAGIC_LEAVE,
                            {"peer_id": self_pid, "room_token": tok_hex, "cseq": cseq},
                            skey,
                            canonical_pmvl_client(tok_hex, self_pid, cseq),
                        )
                    else:
                        pkt = encode_ctrl_packet(VC_MAGIC_LEAVE, {"peer_id": self_pid, "room_token": tok_hex})
                    try:
                        sock.sendto(pkt, host_addr)
                    except OSError:
                        pass
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

        self._audio.stop()
        cur = threading.current_thread()
        for t in list(self._threads):
            if t is not cur and t.is_alive():
                t.join(timeout=1.0)
        if cur not in self._threads:
            self._threads.clear()

        with self._lock:
            self._in_room = False
            self._connecting = False
            self._room_token = b""
            self._kdf_salt = ""
            self._master_key = b""
            self._session_key = b""
            self._client_proto_version = 1
            self._tx_ctrl_seq = 0
            self._rx_host_ctrl_seq = 0
            self._client_nonces.clear()
            self._client_nonce_meta.clear()
            self._peers.clear()
            self._remote_peers.clear()
            self._remote_active_name = ""
            self._last_active_peer_id = 0
            self._rx_buffers.clear()
            self._peer_controls.clear()
            self._peer_prev_volumes.clear()
            self._mic_db = -60.0
            self._speaker_db = -60.0
            self._started_at = 0.0
            if reason:
                self._status_text = reason
            elif was_in_room:
                self._status_text = "Left Voice Chat room."

    def shutdown(self):
        self.leave_room()

    # ---- Worker Loops --------------------------------------------------------

    def _start_worker_threads(self):
        targets = (
            ("PM-VC-Rx", self._rx_loop),
            ("PM-VC-Mix", self._mixer_loop),
            ("PM-VC-Sync", self._sync_loop),
        )
        self._threads = []
        for name, fn in targets:
            t = threading.Thread(target=fn, name=name, daemon=True)
            t.start()
            self._threads.append(t)

    def _on_local_mic_frame(self, pcm16: bytes, db: float):
        now = time.monotonic()
        with self._lock:
            if not self._in_room or self._muted or self._sock is None:
                return
            self._mic_db = db
            if db > VOICE_ACTIVE_THRESHOLD_DB:
                self._last_mic_audio_at = now
            tok = self._room_token
            pid = self._self_peer_id
            self._tx_seq = (self._tx_seq + 1) & 0xFFFFFFFF
            seq = self._tx_seq
            sock = self._sock
            skey = self._session_key
            if self._role == "host":
                me = self._peers.get(pid)
                if me is not None:
                    me.level_db = db
                    if db > VOICE_ACTIVE_THRESHOLD_DB:
                        me.last_audio_at = now
                targets = [(p.addr, p.proto_version) for p in self._peers.values() if p.peer_id != pid and p.addr is not None]
            else:
                targets = [(self._host_addr, self._client_proto_version)] if self._host_addr is not None else []
        if not targets or sock is None or not tok:
            return
        if self._role == "host":
            has_v1 = any(pv < 2 for _d, pv in targets)
            has_v2 = any(pv >= 2 for _d, pv in targets) and bool(skey)
            pkt_v1 = pack_vc_audio(tok, pid, seq, pcm16, sample_rate=VC_SAMPLE_RATE, channels=1) if has_v1 else b""
            pkt_v2 = pack_vc_audio(tok, pid, seq, pcm16, sample_rate=VC_SAMPLE_RATE, channels=1, session_key=skey) if has_v2 else b""
            for dst, pv in targets:
                pkt = pkt_v2 if (pv >= 2 and pkt_v2) else pkt_v1
                if not pkt:
                    continue
                try:
                    sock.sendto(pkt, dst)
                except OSError:
                    pass
        else:
            pkt = pack_vc_audio(
                tok,
                pid,
                seq,
                pcm16,
                sample_rate=VC_SAMPLE_RATE,
                channels=1,
                session_key=(skey if (self._client_proto_version >= 2 and skey) else None),
            )
            try:
                sock.sendto(pkt, targets[0][0])
            except OSError:
                pass

    def _rx_loop(self):
        last_host_contact = time.monotonic()
        while not self._stop_event.is_set():
            sock = self._sock
            if sock is None:
                break
            try:
                data, addr = sock.recvfrom(8192)
            except socket.timeout:
                if self._role == "client" and (time.monotonic() - last_host_contact) > HOST_HEARTBEAT_TIMEOUT_S:
                    self._handle_disconnect_async("Lost connection to room host.")
                    break
                continue
            except OSError:
                break

            try:
                now = time.monotonic()
                audio = unpack_vc_audio(data)
                if audio is not None:
                    tok, sender_id, _seq, rate, ch, flags, pcm = audio
                    if not tok or tok != self._room_token or sender_id == self._self_peer_id or not pcm:
                        continue
                    if self._role == "host":
                        with self._lock:
                            peer = self._peers.get(sender_id)
                            if peer is None or peer.ip != addr[0]:
                                continue
                            if peer.proto_version >= 2:
                                if not verify_vc_audio_mac(data, self._session_key):
                                    continue
                        norm_pcm = decode_vc_audio_to_16k_mono(pcm, sample_rate=rate or VC_SAMPLE_RATE, channels=ch or 1)
                        if not norm_pcm:
                            continue
                        db = compute_pcm16_rms_db(norm_pcm)
                        with self._lock:
                            peer = self._peers.get(sender_id)
                            if peer is None or peer.ip != addr[0]:
                                continue
                            peer.last_seen = now
                            if db > VOICE_ACTIVE_THRESHOLD_DB:
                                peer.last_audio_at = now
                            peer.level_db = db
                            peer.addr = addr
                            jb = self._rx_buffers.setdefault(sender_id, PeerJitterBuffer())
                            jb.push(norm_pcm, now=now)
                            fwd_targets = [(p.addr, p.proto_version) for pid, p in self._peers.items() if pid != sender_id and p.addr is not None]
                            skey = self._session_key
                        if fwd_targets:
                            has_v2 = any(pv >= 2 for _d, pv in fwd_targets) and bool(skey)
                            has_v1 = any(pv < 2 for _d, pv in fwd_targets)
                            pkt_v2 = (data if (flags & AUDIO_FLAG_AUTH_MAC) else sign_vc_audio(data, skey)) if has_v2 else b""
                            pkt_v1 = (strip_vc_audio_mac(data) if (flags & AUDIO_FLAG_AUTH_MAC) else data) if has_v1 else b""
                            for dst, pv in fwd_targets:
                                out_pkt = pkt_v2 if (pv >= 2 and pkt_v2) else pkt_v1
                                if not out_pkt:
                                    continue
                                try:
                                    sock.sendto(out_pkt, dst)
                                except OSError:
                                    pass
                    else:
                        if self._client_proto_version >= 2 and self._session_key:
                            if not verify_vc_audio_mac(data, self._session_key):
                                continue
                        norm_pcm = decode_vc_audio_to_16k_mono(pcm, sample_rate=rate or VC_SAMPLE_RATE, channels=ch or 1)
                        if not norm_pcm:
                            continue
                        last_host_contact = now
                        with self._lock:
                            jb = self._rx_buffers.setdefault(sender_id, PeerJitterBuffer())
                            jb.push(norm_pcm, now=now)
                    continue

                ctrl = decode_ctrl_packet(data)
                if not ctrl:
                    continue
                magic, payload = ctrl
                if self._role == "host":
                    self._handle_host_ctrl(magic, payload, addr, now)
                else:
                    if magic == VC_MAGIC_PEER_SYNC and str(payload.get("room_id") or "") == self._room_id:
                        peers_raw = payload.get("peers")
                        peers_list = peers_raw if isinstance(peers_raw, list) else []
                        if self._client_proto_version >= 2 and self._session_key:
                            cseq = _safe_int(payload.get("cseq"), 0)
                            if cseq <= self._rx_host_ctrl_seq:
                                continue
                            is_vis = bool(payload.get("is_visible", self._visible))
                            act_id = _safe_int(payload.get("active_speaker_id"), 0)
                            if not verify_ctrl_mac(payload, self._session_key, canonical_pmvp_host(self._room_id, cseq, is_vis, peers_list, act_id)):
                                continue
                            self._rx_host_ctrl_seq = cseq
                        last_host_contact = now
                        with self._lock:
                            if "is_visible" in payload:
                                self._visible = bool(payload.get("is_visible", self._visible))
                            self._apply_remote_peers_locked(
                                peers_list,
                                str(payload.get("active_speaker_name") or ""),
                            )
                    elif magic == VC_MAGIC_LEAVE:
                        with self._lock:
                            expected_host = self._host_addr
                            expected_room_id = self._room_id
                            expected_tok_hex = self._room_token.hex() if self._room_token else ""
                            cli_v2 = self._client_proto_version >= 2 and bool(self._session_key)
                            skey = self._session_key
                        if expected_host is None or addr != expected_host:
                            continue
                        if "room_id" in payload and str(payload.get("room_id") or "") != expected_room_id:
                            continue
                        if "room_token" in payload and (not expected_tok_hex or str(payload.get("room_token") or "") != expected_tok_hex):
                            continue
                        reason = str(payload.get("reason") or "Host closed the room.")
                        if cli_v2:
                            cseq = _safe_int(payload.get("cseq"), 0)
                            l_pid = _safe_int(payload.get("peer_id"), 0)
                            l_kicked = bool(payload.get("kicked", False))
                            if cseq <= self._rx_host_ctrl_seq:
                                continue
                            if not verify_ctrl_mac(payload, skey, canonical_pmvl_host(expected_room_id, cseq, l_pid, l_kicked, reason)):
                                continue
                            self._rx_host_ctrl_seq = cseq
                        self._handle_disconnect_async(reason)
                        break
            except Exception as exc:
                if self.log is not None:
                    try:
                        self.log.warn(f"VoiceChat packet error from {addr}: {exc}")
                    except Exception:
                        pass
                continue

    def _handle_disconnect_async(self, reason: str):
        # Leave cleanup to a short daemon thread if called from _rx_loop so threads don't deadlock joining self
        threading.Thread(target=lambda: self.leave_room(reason), name="PM-VC-Close", daemon=True).start()

    def _handle_host_ctrl(self, magic: bytes, payload: dict, addr: tuple[str, int], now: float):
        sock = self._sock
        if sock is None:
            return
        if magic == VC_MAGIC_DISCOVER:
            req_room = str(payload.get("room_name") or "").strip()
            exact = req_room == self._room_name
            if not self._visible and not exact:
                return
            if req_room and not exact:
                return
            nonce = secrets.token_hex(8)
            with self._lock:
                expired = [ip for ip, (_n, exp) in self._client_nonces.items() if exp < now]
                for ip in expired:
                    self._client_nonces.pop(ip, None)
                    self._client_nonce_meta.pop(ip, None)
                if len(self._client_nonces) >= 256 and addr[0] not in self._client_nonces:
                    oldest_ip = min(self._client_nonces, key=lambda ip: self._client_nonces[ip][1])
                    self._client_nonces.pop(oldest_ip, None)
                    self._client_nonce_meta.pop(oldest_ip, None)
                self._client_nonces[addr[0]] = (nonce, now + NONCE_TTL_S)
                self._client_nonce_meta[addr[0]] = (nonce, False, 0.0, 0, 0)
                count = len(self._peers)
            reply = encode_ctrl_packet(
                VC_MAGIC_ROOM_INFO,
                {
                    "v": VC_PROTO_VERSION,
                    "room_id": self._room_id,
                    "room_name": self._room_name,
                    "has_password": bool(self._password),
                    "is_visible": bool(self._visible),
                    "kdf_salt": self._kdf_salt,
                    "kdf_iter": VC_KDF_ITERATIONS,
                    "nonce": nonce,
                    "host_name": self._nickname,
                    "host_device": self._device_model,
                    "host_platform": self._platform_id,
                    "peer_count": count,
                    "mode_hint": "voicechat",
                },
            )
            try:
                sock.sendto(reply, addr)
            except OSError:
                pass
            return

        if magic == VC_MAGIC_JOIN:
            req_room = str(payload.get("room_name") or "").strip()
            if req_room != self._room_name:
                ack = encode_ctrl_packet(
                    VC_MAGIC_JOIN_ACK,
                    {"ok": False, "error": f"Room '{req_room}' does not match hosted room '{self._room_name}'."},
                )
                try:
                    sock.sendto(ack, addr)
                except OSError:
                    pass
                return

            proof_v2 = str(payload.get("proof_v2") or "")
            raw_pid = _safe_int(payload.get("peer_id"), 0)
            peer_proto = 1
            if proof_v2:
                req_nonce = str(payload.get("nonce") or "")
                with self._lock:
                    nonce_entry = self._client_nonces.get(addr[0])
                    meta = self._client_nonce_meta.get(addr[0])
                    nonce_valid = (
                        nonce_entry is not None
                        and nonce_entry[1] >= now
                        and req_nonce != ""
                        and nonce_entry[0] == req_nonce
                    )
                    in_grace = (
                        nonce_valid
                        and meta is not None
                        and meta[0] == req_nonce
                        and meta[1] is True
                        and now <= meta[2]
                        and addr[1] == meta[3]
                        and raw_pid == meta[4]
                    )
                    already_used = (
                        nonce_valid
                        and meta is not None
                        and meta[0] == req_nonce
                        and meta[1] is True
                        and not in_grace
                    )
                    if not nonce_valid or already_used:
                        fresh_nonce = secrets.token_hex(8)
                        self._client_nonces[addr[0]] = (fresh_nonce, now + NONCE_TTL_S)
                        self._client_nonce_meta[addr[0]] = (fresh_nonce, False, 0.0, 0, 0)
                    else:
                        fresh_nonce = ""

                if fresh_nonce:
                    ack = encode_ctrl_packet(
                        VC_MAGIC_JOIN_ACK,
                        {
                            "ok": False,
                            "retry_auth": True,
                            "v": VC_PROTO_VERSION,
                            "nonce": fresh_nonce,
                            "kdf_salt": self._kdf_salt,
                            "kdf_iter": VC_KDF_ITERATIONS,
                            "error": "Challenge expired; retrying...",
                        },
                    )
                    try:
                        sock.sendto(ack, addr)
                    except OSError:
                        pass
                    return

                if not verify_password_proof_v2(self._master_key, self._room_name, req_nonce, proof_v2):
                    with self._lock:
                        self._client_nonces.pop(addr[0], None)
                        self._client_nonce_meta.pop(addr[0], None)
                    ack = encode_ctrl_packet(
                        VC_MAGIC_JOIN_ACK,
                        {
                            "ok": False,
                            "retry_auth": False,
                            "error": "Incorrect room password." if self._password else "Room verification failed.",
                        },
                    )
                    try:
                        sock.sendto(ack, addr)
                    except OSError:
                        pass
                    return

                with self._lock:
                    self._client_nonce_meta[addr[0]] = (req_nonce, True, now + NONCE_GRACE_S, addr[1], raw_pid)
                peer_proto = VC_PROTO_VERSION
            else:
                with self._lock:
                    nonce_entry = self._client_nonces.get(addr[0])
                    meta = self._client_nonce_meta.get(addr[0])
                    if nonce_entry is not None and nonce_entry[1] >= now:
                        if meta is not None and meta[0] == nonce_entry[0] and meta[1] is True:
                            # Do not allow v1 proof to downgrade/replay a nonce already consumed by v2
                            fresh_nonce = secrets.token_hex(8)
                            self._client_nonces[addr[0]] = (fresh_nonce, now + NONCE_TTL_S)
                            self._client_nonce_meta[addr[0]] = (fresh_nonce, False, 0.0, 0, 0)
                            ack = encode_ctrl_packet(
                                VC_MAGIC_JOIN_ACK,
                                {
                                    "ok": False,
                                    "retry_auth": True,
                                    "nonce": fresh_nonce,
                                    "error": "Challenge expired; please retry.",
                                },
                            )
                            try:
                                sock.sendto(ack, addr)
                            except OSError:
                                pass
                            return
                        nonce = nonce_entry[0]
                    else:
                        nonce = self._host_nonce
                proof = str(payload.get("proof") or "")
                if not verify_password_proof(self._room_name, self._password, nonce, proof):
                    ack = encode_ctrl_packet(
                        VC_MAGIC_JOIN_ACK,
                        {"ok": False, "error": "Incorrect room password." if self._password else "Room verification failed."},
                    )
                    try:
                        sock.sendto(ack, addr)
                    except OSError:
                        pass
                    return

            pid = raw_pid
            if pid <= 1:
                pid = secrets.randbits(31) or 2
                if pid <= 1:
                    pid = 2
            nick = str(payload.get("nickname") or addr[0]).strip()[:28] or addr[0]
            dev = str(payload.get("device_model") or "").strip()[:28]
            plat = normalize_platform_id(str(payload.get("platform") or ""), dev)
            with self._lock:
                existing = self._peers.get(pid)
                if existing is not None and existing.ip != addr[0]:
                    while pid <= 1 or pid in self._peers:
                        pid = secrets.randbits(31) or 2
                        if pid <= 1:
                            pid = 2
                for old_pid in [opid for opid, orec in self._peers.items() if opid != pid and orec.ip == addr[0] and orec.addr == addr]:
                    self._peers.pop(old_pid, None)
                    self._rx_buffers.pop(old_pid, None)
                self._peers[pid] = _PeerRecord(
                    peer_id=pid,
                    nickname=nick,
                    device_model=dev,
                    platform=plat,
                    ip=addr[0],
                    addr=addr,
                    is_host=False,
                    talking=True,
                    muted=False,
                    last_seen=now,
                    proto_version=peer_proto,
                    last_ctrl_seq=0,
                )
                roster, active_id, active_name = self._build_host_roster_locked(now)
            ack = encode_ctrl_packet(
                VC_MAGIC_JOIN_ACK,
                {
                    "ok": True,
                    "v": peer_proto,
                    "room_id": self._room_id,
                    "room_name": self._room_name,
                    "has_password": bool(self._password),
                    "is_visible": bool(self._visible),
                    "room_token": self._room_token.hex(),
                    "peer_id": pid,
                    "sample_rate": VC_SAMPLE_RATE,
                    "peers": roster,
                    "active_speaker_id": active_id,
                    "active_speaker_name": active_name,
                },
            )
            try:
                sock.sendto(ack, addr)
            except OSError:
                pass
            self._sync_wake.set()
            return

        if magic == VC_MAGIC_PEER_SYNC:
            tok_hex = str(payload.get("room_token") or "")
            if tok_hex != self._room_token.hex():
                return
            pid = _safe_int(payload.get("peer_id"), 0)
            if pid <= 1:
                return
            with self._lock:
                rec = self._peers.get(pid)
                if rec is None or rec.ip != addr[0]:
                    return
                if rec.proto_version >= 2 and self._session_key:
                    cseq = _safe_int(payload.get("cseq"), 0)
                    if cseq <= rec.last_ctrl_seq:
                        return
                    p_muted = bool(payload.get("muted", rec.muted))
                    p_nick = str(payload.get("nickname") or "")
                    if not verify_ctrl_mac(payload, self._session_key, canonical_pmvp_client(tok_hex, pid, cseq, p_muted, p_nick)):
                        return
                    rec.last_ctrl_seq = cseq
                rec.last_seen = now
                rec.addr = addr
                rec.muted = bool(payload.get("muted", rec.muted))
                if rec.muted:
                    rec.level_db = -60.0
                    rec.last_audio_at = 0.0
                rec.talking = not rec.muted
                if payload.get("nickname"):
                    rec.nickname = str(payload["nickname"]).strip()[:28] or rec.nickname
                if payload.get("device_model"):
                    rec.device_model = str(payload["device_model"]).strip()[:28]
                if payload.get("platform"):
                    rec.platform = normalize_platform_id(str(payload.get("platform") or ""), rec.device_model)
            return

        if magic == VC_MAGIC_LEAVE:
            tok_hex = str(payload.get("room_token") or "")
            if tok_hex != self._room_token.hex():
                return
            pid = _safe_int(payload.get("peer_id"), 0)
            if pid <= 1:
                return
            with self._lock:
                rec = self._peers.get(pid)
                if rec is None or rec.ip != addr[0]:
                    return
                if rec.proto_version >= 2 and self._session_key:
                    cseq = _safe_int(payload.get("cseq"), 0)
                    if cseq <= rec.last_ctrl_seq:
                        return
                    if not verify_ctrl_mac(payload, self._session_key, canonical_pmvl_client(tok_hex, pid, cseq)):
                        return
                    rec.last_ctrl_seq = cseq
                removed = self._peers.pop(pid, None)
                self._rx_buffers.pop(pid, None)
            if removed is not None:
                self._sync_wake.set()

    def _mixer_loop(self):
        next_t = time.monotonic()
        while not self._stop_event.is_set():
            now = time.monotonic()
            with self._lock:
                frames_with_gains: list[tuple[bytes, float]] = []
                if not self._deafened:
                    for pid, jb in list(self._rx_buffers.items()):
                        frm = jb.pop(now=now)
                        if frm is not None:
                            l_muted, l_vol = self._peer_controls.get(pid, (False, 1.0))
                            if not l_muted and l_vol > 0.001:
                                frames_with_gains.append((frm, l_vol))
                deafened = self._deafened
            if frames_with_gains and not deafened:
                mixed, spk_db = mix_pcm16_weighted(frames_with_gains)
                with self._lock:
                    self._speaker_db = spk_db
                self._audio.write_playback_frame(mixed)
            else:
                with self._lock:
                    self._speaker_db = -60.0
            next_t += 0.010
            delay = next_t - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                next_t = time.monotonic()

    def _sync_loop(self):
        while not self._stop_event.is_set():
            self._sync_wake.wait(timeout=0.55)
            self._sync_wake.clear()
            if self._stop_event.is_set():
                break
            sock = self._sock
            if sock is None:
                break
            now = time.monotonic()
            if self._role == "host":
                with self._lock:
                    expired = [pid for pid, p in self._peers.items() if not p.is_host and (now - p.last_seen) > PEER_TIMEOUT_S]
                    for pid in expired:
                        self._peers.pop(pid, None)
                        self._rx_buffers.pop(pid, None)
                    roster, active_id, active_name = self._build_host_roster_locked(now)
                    targets = [(p.addr, p.proto_version) for p in self._peers.values() if p.addr is not None]
                    sync_payload = {
                        "room_id": self._room_id,
                        "room_name": self._room_name,
                        "is_visible": bool(self._visible),
                        "peers": roster,
                        "active_speaker_id": active_id,
                        "active_speaker_name": active_name,
                    }
                    has_v1 = any(pv < 2 for _d, pv in targets)
                    has_v2 = any(pv >= 2 for _d, pv in targets) and bool(self._session_key)
                    pkt_v1 = encode_ctrl_packet(VC_MAGIC_PEER_SYNC, sync_payload) if has_v1 else b""
                    if has_v2:
                        self._tx_ctrl_seq += 1
                        cseq = self._tx_ctrl_seq
                        pkt_v2 = sign_ctrl_payload(
                            VC_MAGIC_PEER_SYNC,
                            {**sync_payload, "cseq": cseq},
                            self._session_key,
                            canonical_pmvp_host(self._room_id, cseq, bool(self._visible), roster, active_id),
                        )
                    else:
                        pkt_v2 = b""
                for dst, pv in targets:
                    pkt = pkt_v2 if (pv >= 2 and pkt_v2) else pkt_v1
                    if not pkt:
                        continue
                    try:
                        sock.sendto(pkt, dst)
                    except OSError:
                        pass
            else:
                with self._lock:
                    addr = self._host_addr
                    tok_hex = self._room_token.hex()
                    cli_v2 = self._client_proto_version >= 2 and bool(self._session_key)
                    base_payload = {
                        "room_token": tok_hex,
                        "peer_id": self._self_peer_id,
                        "nickname": self._nickname,
                        "device_model": self._device_model,
                        "platform": self._platform_id,
                        "mode": "voicechat",
                        "talking": not self._muted,
                        "muted": self._muted,
                    }
                    if cli_v2:
                        self._tx_ctrl_seq += 1
                        cseq = self._tx_ctrl_seq
                        pkt = sign_ctrl_payload(
                            VC_MAGIC_PEER_SYNC,
                            {**base_payload, "cseq": cseq},
                            self._session_key,
                            canonical_pmvp_client(tok_hex, self._self_peer_id, cseq, self._muted, self._nickname),
                        )
                    else:
                        pkt = encode_ctrl_packet(VC_MAGIC_PEER_SYNC, base_payload)
                if addr is not None:
                    try:
                        sock.sendto(pkt, addr)
                    except OSError:
                        pass

    def _build_host_roster_locked(self, now: float) -> tuple[list[dict], int, str]:
        best_id = 0
        best_score = -1000.0
        best_name = ""
        prev_active_id = self._last_active_peer_id
        for pid, rec in self._peers.items():
            if not rec.muted and rec.last_audio_at > 0 and (now - rec.last_audio_at) <= ACTIVE_SPEAKER_HOLD_S:
                score = rec.level_db + 100.0
                if pid == prev_active_id:
                    score += ACTIVE_SPEAKER_HYSTERESIS_DB
                if score > best_score:
                    best_score = score
                    best_id = pid
                    best_name = rec.nickname
        self._last_active_peer_id = best_id
        roster = []
        ordered = sorted(self._peers.values(), key=lambda p: (0 if p.is_host else 1, p.nickname.lower(), p.peer_id))
        for rec in ordered:
            speaking = not rec.muted and rec.last_audio_at > 0 and (now - rec.last_audio_at) <= ACTIVE_SPEAKER_HOLD_S
            roster.append(
                {
                    "peer_id": rec.peer_id,
                    "nickname": rec.nickname,
                    "device_model": rec.device_model,
                    "platform": rec.platform,
                    "ip": rec.ip,
                    "mode": "voicechat",
                    "is_host": rec.is_host,
                    "talking": bool(not rec.muted and (speaking or rec.last_audio_at == 0)),
                    "muted": rec.muted,
                    "active_speaker": rec.peer_id == best_id,
                    "level_db": round(rec.level_db if speaking else -60.0, 1),
                }
            )
        return roster, best_id, best_name

    def _apply_remote_peers_locked(self, peers_raw: list[dict], active_speaker_name: str):
        parsed: list[VoiceChatPeer] = []
        for item in peers_raw:
            if not isinstance(item, dict):
                continue
            pid = _safe_int(item.get("peer_id"), 0)
            if pid == 0:
                continue
            is_self = pid == self._self_peer_id
            dev = str(item.get("device_model") or "")
            plat = normalize_platform_id(str(item.get("platform") or ""), dev)
            l_muted, l_vol = self._peer_controls.get(pid, (False, 1.0))
            parsed.append(
                VoiceChatPeer(
                    peer_id=pid,
                    nickname=str(item.get("nickname") or "Device"),
                    device_model=dev,
                    platform=plat,
                    ip=str(item.get("ip") or ""),
                    is_host=bool(item.get("is_host", False)),
                    is_self=is_self,
                    talking=(not self._muted) if is_self else bool(item.get("talking", False)),
                    muted=self._muted if is_self else bool(item.get("muted", False)),
                    active_speaker=bool(item.get("active_speaker", False)),
                    level_db=self._mic_db if is_self else _safe_float(item.get("level_db"), -60.0),
                    locally_muted=l_muted,
                    local_volume=l_vol,
                )
            )
        self._remote_peers = parsed
        self._remote_active_name = active_speaker_name

    def snapshot(self) -> VoiceChatStateSnapshot:
        now = time.monotonic()
        with self._lock:
            if self._role == "host" and self._in_room:
                roster, _active_id, active_name = self._build_host_roster_locked(now)
                peers = []
                for item in roster:
                    pid = item["peer_id"]
                    l_muted, l_vol = self._peer_controls.get(pid, (False, 1.0))
                    peers.append(
                        VoiceChatPeer(
                            peer_id=pid,
                            nickname=item["nickname"],
                            device_model=item["device_model"],
                            platform=normalize_platform_id(item.get("platform", ""), item["device_model"]),
                            ip=item["ip"],
                            is_host=item["is_host"],
                            is_self=(pid == self._self_peer_id),
                            talking=item["talking"],
                            muted=item["muted"],
                            active_speaker=item["active_speaker"],
                            level_db=item["level_db"],
                            locally_muted=l_muted,
                            local_volume=l_vol,
                        )
                    )
            else:
                peers = []
                for p in self._remote_peers:
                    l_muted, l_vol = self._peer_controls.get(p.peer_id, (False, 1.0))
                    peers.append(
                        VoiceChatPeer(
                            peer_id=p.peer_id,
                            nickname=p.nickname,
                            device_model=p.device_model,
                            platform=p.platform,
                            ip=p.ip,
                            is_host=p.is_host,
                            is_self=p.is_self,
                            talking=(not self._muted) if p.is_self else p.talking,
                            muted=self._muted if p.is_self else p.muted,
                            active_speaker=p.active_speaker,
                            level_db=self._mic_db if p.is_self else p.level_db,
                            locally_muted=l_muted,
                            local_volume=l_vol,
                        )
                    )
                active_name = self._remote_active_name

            return VoiceChatStateSnapshot(
                in_room=self._in_room,
                connecting=self._connecting,
                scanning=self._scanning,
                role=self._role,
                room_id=self._room_id,
                room_name=self._room_name,
                has_password=bool(self._password),
                visible=self._visible,
                host_ip=self._host_ip,
                port=self._port,
                self_peer_id=self._self_peer_id,
                nickname=self._nickname,
                device_model=self._device_model,
                platform=self._platform_id,
                muted=self._muted,
                deafened=self._deafened,
                mic_gain=self._mic_gain,
                mic_db=self._mic_db,
                speaker_db=self._speaker_db,
                elapsed_seconds=int(max(0, now - self._started_at)) if (self._in_room and self._started_at) else 0,
                status_text=self._status_text,
                error_text=self._error_text,
                scan_status=self._scan_status,
                active_speaker_name=active_name,
                mic_backend=self._audio.mic_backend,
                speaker_backend=self._audio.speaker_backend,
                nearby_rooms=list(self._nearby_rooms),
                peers=peers,
            )
