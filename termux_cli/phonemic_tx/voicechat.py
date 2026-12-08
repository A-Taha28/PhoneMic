"""Real-time multi-device LAN Voice Chat room session engine (Host + Client, pure stdlib)."""

from __future__ import annotations

from collections import deque
import array
import math
import os
import secrets
import shutil
import socket
import sys
import threading
import time
from dataclasses import dataclass, field

from . import DEFAULT_VC_PORT
from .audio_backends import CaptureStream, WakeLockGuard, inspect_environment, open_capture_stream
from .discovery import get_local_interfaces
from .protocol import FrameProcessor, db_to_gain
from .vc_protocol import (
    CTRL_DISCOVER,
    CTRL_JOIN,
    CTRL_JOIN_ACK,
    CTRL_LEAVE,
    CTRL_PEER_SYNC,
    CTRL_ROOM_INFO,
    PeerInfo,
    PeerJitterBuffer,
    RoomJoinError,
    VC_CHANNELS,
    VC_FRAME_BYTES,
    VC_SAMPLE_RATE,
    VoiceChatSnapshot,
    decode_ctrl_packet,
    derive_room_token,
    discover_rooms,
    encode_ctrl_packet,
    mix_pcm16_frames,
    normalize_platform_id,
    open_playback_stream,
    pack_vc_audio,
    unpack_vc_audio,
    verify_password_proof,
    make_password_proof,
)


def default_nickname() -> str:
    env = inspect_environment(auto_start_pulse=False, include_termux_telemetry=False)
    if env.device_model:
        return env.device_model[:24]
    host = socket.gethostname() or "Termux"
    return host[:24]


@dataclass
class VoiceChatConfig:
    role: str = "host"  # "host" or "client"
    mode: str = "voicechat"  # Real-time full-duplex voice chat
    room_name: str = "room-1"
    password: str = ""
    nickname: str = ""
    device_model: str = ""
    host: str = ""
    port: int = DEFAULT_VC_PORT
    prefer_usb: bool = False
    backend: str = "auto"
    input_device: str = ""
    gain_db: float = 0.0
    speaker_volume: float = 1.0
    wakelock: bool = True
    no_audio: bool = False
    gate_db: float | None = None
    discover_timeout: float = 1.6
    platform: str = ""


@dataclass
class _PeerRecord:
    peer_id: int
    nickname: str
    device_model: str
    ip: str
    addr: tuple[str, int] | None = None
    mode: str = "voicechat"
    is_host: bool = False
    talking: bool = False
    muted: bool = False
    last_seen: float = field(default_factory=time.monotonic)
    last_audio_at: float = 0.0
    level_db: float = -60.0
    rx_packets: int = 0
    tx_packets: int = 0
    platform: str = "unknown"


class VoiceChatSession:
    """Runs a real-time multi-device LAN Voice Chat room as either Host or Client."""

    PEER_TIMEOUT_SEC = 12.0
    ACTIVE_SPEAKER_HOLD_SEC = 0.55

    def __init__(
        self,
        cfg: VoiceChatConfig,
        capture_factory=open_capture_stream,
        playback_factory=open_playback_stream,
    ):
        self.cfg = cfg
        self.cfg.role = "host" if str(cfg.role).lower() == "host" else "client"
        self.cfg.mode = "voicechat"
        self.cfg.room_name = (cfg.room_name or "room-1").strip()[:32]
        self.cfg.nickname = (cfg.nickname or default_nickname()).strip()[:28]
        env = None
        if not self.cfg.device_model or not self.cfg.platform:
            env = inspect_environment(auto_start_pulse=False, include_termux_telemetry=False)
        if not self.cfg.device_model:
            self.cfg.device_model = env.device_model or ("Termux" if env.is_termux else os.uname().sysname)
        detected_platform = (
            self.cfg.platform
            or ("termux" if (env and env.is_termux) else ("windows" if sys.platform.startswith("win") else "linux"))
        )
        self._platform_id = normalize_platform_id(detected_platform, self.cfg.device_model)

        self._capture_factory = capture_factory
        self._playback_factory = playback_factory
        self._processor = FrameProcessor()
        self._wakelock = WakeLockGuard(enabled=cfg.wakelock)

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._sync_wake = threading.Event()
        self._threads: list[threading.Thread] = []

        self._self_peer_id = secrets.randbits(31) or 1
        self._room_id = secrets.token_hex(4) if self.cfg.role == "host" else ""
        self._room_token = (
            derive_room_token(self._room_id, self.cfg.room_name, self.cfg.password)
            if self.cfg.role == "host"
            else b""
        )
        self._host_nonce = secrets.token_hex(8)
        self._client_nonces: dict[str, str] = {}
        self._host_addr: tuple[str, int] | None = None
        self._sock: socket.socket | None = None
        self._capture = None
        self._playback = None

        self._state = "starting"
        self._status_msg = "Initializing..."
        self._talking = True
        self._muted = False
        self._deafened = False
        self._gain_db = max(-12.0, min(12.0, float(cfg.gain_db)))
        self._speaker_volume = max(0.0, min(2.0, float(cfg.speaker_volume)))
        self._backend_name = ""
        self._playback_name = ""
        self._started_at = 0.0
        self._tx_seq = 0
        self._packets_tx = 0
        self._packets_rx = 0
        self._mic_level = 0.0
        self._mic_db = -60.0
        self._mic_peak_hold_db = -60.0
        self._mic_peak_at = 0.0
        self._speaker_db = -60.0
        self._events: deque[str] = deque(maxlen=8)

        self._peers: dict[int, _PeerRecord] = {}
        self._rx_queues: dict[int, PeerJitterBuffer] = {}
        self._remote_peers_snapshot: list[PeerInfo] = []
        self._remote_active_id: int = 0
        self._remote_active_name: str = ""
        self._sync_dirty = False
        self._remote_has_password = False

    def _add_event_locked(self, msg: str):
        if msg:
            self._events.append(f"{time.strftime('%H:%M:%S')} {msg}")

    def _init_socket(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        if self.cfg.role == "host":
            sock.bind(("0.0.0.0", int(self.cfg.port)))
            self._host_addr = (self._pick_display_ip(), int(self.cfg.port))
            self._peers[self._self_peer_id] = _PeerRecord(
                peer_id=self._self_peer_id,
                nickname=self.cfg.nickname,
                device_model=self.cfg.device_model,
                ip=self._host_addr[0],
                addr=None,
                mode=self.cfg.mode,
                is_host=True,
                talking=self._talking,
                muted=self._muted,
                platform=self._platform_id,
            )
        else:
            sock.bind(("0.0.0.0", 0))
        sock.settimeout(0.25)
        self._sock = sock

    def _pick_display_ip(self) -> str:
        nics = get_local_interfaces()
        for nic in nics:
            if nic.ip and not nic.ip.startswith("127."):
                return nic.ip
        return "127.0.0.1"

    def _join_as_client(self):
        """Discover matching room (or query explicit host) and verify room name + password."""
        assert self._sock is not None
        room_target = None
        if self.cfg.host.strip():
            hits = discover_rooms(
                port=int(self.cfg.port),
                timeout=max(0.8, min(2.0, self.cfg.discover_timeout)),
                explicit_host=self.cfg.host.strip(),
            )
            for hit in hits:
                if hit.room_name == self.cfg.room_name:
                    room_target = hit
                    break
            if room_target is None and hits:
                names = ", ".join(h.room_name for h in hits)
                raise RoomJoinError(
                    f"Host {self.cfg.host}:{self.cfg.port} is hosting '{names}', not '{self.cfg.room_name}'."
                )
            if room_target is None:
                raise RoomJoinError(f"No PhoneMic voice room answered at {self.cfg.host}:{self.cfg.port}.")
        else:
            hits = discover_rooms(
                port=int(self.cfg.port),
                timeout=self.cfg.discover_timeout,
                prefer_usb=self.cfg.prefer_usb,
                room_name_filter=self.cfg.room_name,
            )
            for hit in hits:
                if hit.room_name == self.cfg.room_name:
                    room_target = hit
                    break
            if room_target is None:
                if hits:
                    avail = ", ".join(f"{h.room_name}{' [locked]' if h.has_password else ''}" for h in hits)
                    raise RoomJoinError(
                        f"Room '{self.cfg.room_name}' was not found. Nearby rooms: {avail}"
                    )
                raise RoomJoinError(
                    f"Room '{self.cfg.room_name}' not found on LAN (port {self.cfg.port}). "
                    f"Check Wi-Fi/hotspot or pass --host <HOST_IP>."
                )

        proof = make_password_proof(room_target.room_name, self.cfg.password, room_target.nonce)
        join_pkt = encode_ctrl_packet(
            CTRL_JOIN,
            {
                "peer_id": self._self_peer_id,
                "room_name": self.cfg.room_name,
                "nickname": self.cfg.nickname,
                "device_model": self.cfg.device_model,
                "platform": self._platform_id,
                "mode": self.cfg.mode,
                "proof": proof,
            },
        )
        host_addr = (room_target.host_ip, int(room_target.port))
        deadline = time.monotonic() + 2.6
        ack = None
        last_send = 0.0
        while time.monotonic() < deadline:
            now = time.monotonic()
            if now - last_send >= 0.7:
                self._sock.sendto(join_pkt, host_addr)
                last_send = now
            try:
                data, _src = self._sock.recvfrom(8192)
            except socket.timeout:
                continue
            parsed = decode_ctrl_packet(data)
            if parsed and parsed[0] == CTRL_JOIN_ACK:
                ack = parsed[1]
                break

        if ack is None:
            raise RoomJoinError(f"Timed out waiting for host {host_addr[0]}:{host_addr[1]} to accept join.")
        if not ack.get("ok", False):
            raise RoomJoinError(str(ack.get("error") or "Host rejected join request."))

        tok_hex = str(ack.get("room_token") or "")
        try:
            self._room_token = bytes.fromhex(tok_hex)[:8]
        except ValueError as exc:
            raise RoomJoinError("Invalid room session token received from host.") from exc
        if len(self._room_token) != 8:
            raise RoomJoinError("Incomplete room session token received from host.")

        self._room_id = str(ack.get("room_id") or room_target.room_id)
        self._host_addr = host_addr
        self._remote_has_password = bool(ack.get("has_password", room_target.has_password))
        peers_raw = ack.get("peers") or []
        self._apply_remote_peers(peers_raw, int(ack.get("active_speaker_id") or 0), str(ack.get("active_speaker_name") or ""))

    def start(self):
        """Open socket, join/create room, start audio capture, playback, and network threads."""
        self._stop_event.clear()
        self._sync_wake.clear()
        self._started_at = time.monotonic()
        self._init_socket()

        if self.cfg.role == "client":
            try:
                self._join_as_client()
            except Exception:
                if self._sock is not None:
                    try:
                        self._sock.close()
                    except OSError:
                        pass
                    self._sock = None
                raise

        # Open playback before capture so OpenSL ES / PulseAudio output initializes cleanly first
        play = self._playback_factory(rate=VC_SAMPLE_RATE, channels=VC_CHANNELS, no_audio=self.cfg.no_audio)
        self._playback = play
        self._playback_name = play.backend_name

        try:
            cap = self._capture_factory(
                backend=self.cfg.backend,
                rate=VC_SAMPLE_RATE,
                channels=VC_CHANNELS,
                device=self.cfg.input_device,
            )
            self._capture = cap
            self._backend_name = cap.backend_name
        except Exception as exc:  # noqa: BLE001
            try:
                play.close()
            except Exception:  # noqa: BLE001
                pass
            self._playback = None
            if self._sock is not None:
                try:
                    self._sock.close()
                except OSError:
                    pass
                self._sock = None
            raise RoomJoinError(f"Could not open microphone: {exc}") from exc

        self._wakelock.acquire()

        with self._lock:
            self._state = "active"
            if self.cfg.role == "host":
                self._status_msg = f"Hosting '{self.cfg.room_name}' on port {self.cfg.port}"
                self._add_event_locked(f"Created room '{self.cfg.room_name}'")
            else:
                h_ip = self._host_addr[0] if self._host_addr else "?"
                self._status_msg = f"Connected to '{self.cfg.room_name}' ({h_ip})"
                self._add_event_locked(f"Joined room '{self.cfg.room_name}' ({h_ip})")
            if play.note:
                self._add_event_locked(play.note)

        targets = [
            ("PhoneMic-VC-Rx", self._rx_loop),
            ("PhoneMic-VC-Capture", self._capture_loop),
            ("PhoneMic-VC-MixPlay", self._mixer_loop),
            ("PhoneMic-VC-Sync", self._sync_loop),
        ]
        for name, fn in targets:
            t = threading.Thread(target=fn, name=name, daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self, timeout: float = 1.8):
        self._stop_event.set()
        self._sync_wake.set()
        sock = self._sock
        if sock is not None:
            try:
                if self.cfg.role == "host":
                    pkt = encode_ctrl_packet(CTRL_LEAVE, {"reason": "Host closed the room."})
                    with self._lock:
                        addrs = [p.addr for p in self._peers.values() if p.addr is not None]
                    for addr in addrs:
                        try:
                            sock.sendto(pkt, addr)
                        except OSError:
                            pass
                elif self._host_addr is not None and self._room_token:
                    pkt = encode_ctrl_packet(
                        CTRL_LEAVE,
                        {"peer_id": self._self_peer_id, "room_token": self._room_token.hex()},
                    )
                    try:
                        sock.sendto(pkt, self._host_addr)
                    except OSError:
                        pass
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
            self._sock = None

        if self._capture is not None:
            try:
                self._capture.close()
            except Exception:  # noqa: BLE001
                pass
            self._capture = None

        if self._playback is not None:
            try:
                self._playback.close()
            except Exception:  # noqa: BLE001
                pass
            self._playback = None

        for t in self._threads:
            if t.is_alive():
                t.join(timeout=timeout)
        self._threads.clear()
        self._wakelock.release()
        with self._lock:
            if self._state != "closed":
                self._state = "stopped"
                self._status_msg = "Disconnected"

    # ---- Interactive Controls ----

    def toggle_talk(self) -> bool:
        """Toggle mic active/muted in real-time voice chat (returns True when unmuted)."""
        return not self.toggle_mute()

    def toggle_mute(self) -> bool:
        with self._lock:
            self._muted = not self._muted
            if self._muted:
                self._talking = False
                self._mic_level = 0.0
                self._mic_db = -60.0
                self._add_event_locked("Mic muted")
            else:
                self._talking = True
                self._add_event_locked("Mic unmuted")
            if self._self_peer_id in self._peers:
                self._peers[self._self_peer_id].muted = self._muted
                self._peers[self._self_peer_id].talking = self._talking
            self._sync_dirty = True
            res = self._muted
        self._sync_wake.set()
        return res

    def toggle_deafen(self) -> bool:
        with self._lock:
            self._deafened = not self._deafened
            self._add_event_locked("Speaker muted" if self._deafened else "Speaker enabled")
            return self._deafened

    def step_gain_db(self, delta: float) -> float:
        with self._lock:
            self._gain_db = max(-12.0, min(12.0, round(self._gain_db + delta, 1)))
            self._add_event_locked(f"Mic gain {self._gain_db:+.1f} dB")
            return self._gain_db

    def step_volume(self, delta: float) -> float:
        with self._lock:
            self._speaker_volume = max(0.0, min(2.0, round(self._speaker_volume + delta, 2)))
            self._add_event_locked(f"Speaker vol {int(round(self._speaker_volume * 100))}%")
            return self._speaker_volume

    # ---- Peer Roster & Snapshot ----

    def _compute_host_roster_locked(self, now: float) -> tuple[list[dict], int, str]:
        best_id = 0
        best_score = -1.0
        best_name = ""
        for pid, rec in self._peers.items():
            if not rec.muted and (now - rec.last_audio_at) <= self.ACTIVE_SPEAKER_HOLD_SEC:
                score = rec.level_db + (100.0 if rec.last_audio_at > 0 else 0.0)
                if score > best_score:
                    best_score = score
                    best_id = pid
                    best_name = rec.nickname

        roster: list[dict] = []
        for rec in sorted(self._peers.values(), key=lambda p: (0 if p.is_host else 1, p.nickname.lower(), p.peer_id)):
            is_active = rec.peer_id == best_id
            is_talk = rec.talking or ((now - rec.last_audio_at) <= self.ACTIVE_SPEAKER_HOLD_SEC and not rec.muted)
            ago_ms = 0 if rec.peer_id == self._self_peer_id else max(0, int((now - rec.last_seen) * 1000.0))
            roster.append(
                {
                    "peer_id": rec.peer_id,
                    "nickname": rec.nickname,
                    "device_model": rec.device_model,
                    "platform": rec.platform,
                    "ip": rec.ip,
                    "mode": rec.mode,
                    "is_host": rec.is_host,
                    "talking": bool(is_talk and not rec.muted),
                    "muted": rec.muted,
                    "active_speaker": is_active,
                    "level_db": round(rec.level_db if is_talk else -60.0, 1),
                    "rx_packets": rec.rx_packets,
                    "tx_packets": rec.tx_packets,
                    "last_seen_ago_ms": ago_ms,
                }
            )
        return roster, best_id, best_name

    def _apply_remote_peers(self, peers_raw: list[dict], active_id: int, active_name: str):
        parsed: list[PeerInfo] = []
        with self._lock:
            prev_active = self._remote_active_id
            for item in peers_raw:
                pid = int(item.get("peer_id") or 0)
                if pid == 0:
                    continue
                is_self = pid == self._self_peer_id
                rec = self._peers.get(pid)
                rx_cnt = rec.rx_packets if rec is not None else int(item.get("rx_packets") or 0)
                lvl = rec.level_db if (rec is not None and time.monotonic() - rec.last_audio_at <= self.ACTIVE_SPEAKER_HOLD_SEC) else float(item.get("level_db") or -60.0)
                dev = str(item.get("device_model") or "")
                plat = self._platform_id if is_self else normalize_platform_id(str(item.get("platform") or ""), dev)
                parsed.append(
                    PeerInfo(
                        peer_id=pid,
                        nickname=str(item.get("nickname") or "Peer"),
                        device_model=dev,
                        ip=str(item.get("ip") or ""),
                        mode=str(item.get("mode") or "voicechat"),
                        is_host=bool(item.get("is_host", False)),
                        is_self=is_self,
                        talking=self._talking if is_self else bool(item.get("talking", False)),
                        muted=self._muted if is_self else bool(item.get("muted", False)),
                        active_speaker=(pid == active_id) or bool(item.get("active_speaker", False)),
                        level_db=self._mic_db if is_self else lvl,
                        rx_packets=rx_cnt,
                        tx_packets=self._packets_tx if is_self else int(item.get("tx_packets") or 0),
                        last_seen_ago_ms=0 if is_self else int(item.get("last_seen_ago_ms") or 0),
                        platform=plat,
                    )
                )
            self._remote_peers_snapshot = parsed
            self._remote_active_id = active_id
            self._remote_active_name = active_name
            if active_id and active_id != prev_active and active_id != self._self_peer_id:
                self._add_event_locked(f"Active speaker: {active_name}")

    def snapshot(self) -> VoiceChatSnapshot:
        now = time.monotonic()
        with self._lock:
            if self.cfg.role == "host":
                roster, active_id, active_name = self._compute_host_roster_locked(now)
                peers = [
                    PeerInfo(
                        peer_id=r["peer_id"],
                        nickname=r["nickname"],
                        device_model=r["device_model"],
                        ip=r["ip"],
                        mode=r["mode"],
                        is_host=r["is_host"],
                        is_self=(r["peer_id"] == self._self_peer_id),
                        talking=r["talking"],
                        muted=r["muted"],
                        active_speaker=r["active_speaker"],
                        level_db=r["level_db"],
                        rx_packets=r["rx_packets"],
                        tx_packets=r["tx_packets"],
                        last_seen_ago_ms=r["last_seen_ago_ms"],
                        platform=str(r.get("platform") or self._platform_id),
                    )
                    for r in roster
                ]
            else:
                peers = list(self._remote_peers_snapshot)
                active_id = self._remote_active_id
                active_name = self._remote_active_name

            return VoiceChatSnapshot(
                state=self._state,
                status_message=self._status_msg,
                role=self.cfg.role,
                mode="voicechat",
                room_id=self._room_id,
                room_name=self.cfg.room_name,
                has_password=bool(self.cfg.password) if self.cfg.role == "host" else self._remote_has_password,
                host_ip=self._host_addr[0] if self._host_addr else self.cfg.host,
                port=int(self.cfg.port),
                self_peer_id=self._self_peer_id,
                self_nickname=self.cfg.nickname,
                self_device=self.cfg.device_model,
                talking=self._talking,
                muted=self._muted,
                deafened=self._deafened,
                speaker_auto_muted=False,
                gain_db=self._gain_db,
                speaker_volume=self._speaker_volume,
                backend_name=self._backend_name,
                playback_name=self._playback_name,
                mic_level=self._mic_level,
                mic_db=self._mic_db,
                mic_peak_hold_db=self._mic_peak_hold_db,
                speaker_db=self._speaker_db,
                packets_tx=self._packets_tx,
                packets_rx=self._packets_rx,
                uptime_sec=max(0.0, now - self._started_at) if self._started_at else 0.0,
                wakelock_active=self._wakelock.active,
                active_speaker_id=active_id,
                active_speaker_name=active_name,
                peers=peers,
                events=list(self._events),
            )

    # ---- Network & Audio Loops ----

    def _rx_loop(self):
        sock = self._sock
        if sock is None:
            return
        while not self._stop_event.is_set():
            try:
                data, addr = sock.recvfrom(8192)
            except socket.timeout:
                continue
            except OSError:
                break

            now = time.monotonic()
            # Fast audio path
            audio = unpack_vc_audio(data)
            if audio is not None:
                tok, sender_id, _seq, _rate, _ch, flags, pcm = audio
                if not tok or tok != self._room_token or sender_id == self._self_peer_id or not pcm:
                    continue
                _, db = mix_pcm16_frames([pcm], 1.0)
                if self.cfg.role == "host":
                    with self._lock:
                        peer = self._peers.get(sender_id)
                        if peer is None:
                            continue
                        peer.last_seen = now
                        peer.last_audio_at = now
                        peer.level_db = db
                        peer.rx_packets += 1
                        if flags & 0x01:
                            peer.talking = True
                        targets = [p.addr for pid, p in self._peers.items() if pid != sender_id and p.addr is not None]
                        self._packets_rx += 1
                        jb = self._rx_queues.get(sender_id)
                        if jb is None:
                            jb = PeerJitterBuffer()
                            self._rx_queues[sender_id] = jb
                        jb.push(pcm, now=now)
                    for dst in targets:
                        try:
                            sock.sendto(data, dst)
                        except OSError:
                            pass
                else:
                    with self._lock:
                        self._packets_rx += 1
                        rec = self._peers.get(sender_id)
                        if rec is None:
                            rec = _PeerRecord(peer_id=sender_id, nickname=f"Peer-{sender_id % 1000}", device_model="", ip=addr[0])
                            self._peers[sender_id] = rec
                        rec.last_audio_at = now
                        rec.level_db = db
                        rec.rx_packets += 1
                        jb = self._rx_queues.get(sender_id)
                        if jb is None:
                            jb = PeerJitterBuffer()
                            self._rx_queues[sender_id] = jb
                        jb.push(pcm, now=now)
                continue

            ctrl = decode_ctrl_packet(data)
            if not ctrl:
                continue
            magic, payload = ctrl

            if self.cfg.role == "host":
                self._handle_host_ctrl(magic, payload, addr, now)
            else:
                self._handle_client_ctrl(magic, payload)

    def _handle_host_ctrl(self, magic: bytes, payload: dict, addr: tuple[str, int], now: float):
        sock = self._sock
        if sock is None:
            return
        if magic == CTRL_DISCOVER:
            nonce = secrets.token_hex(8)
            with self._lock:
                self._client_nonces[addr[0]] = nonce
                count = len(self._peers)
                mode_hint = self.cfg.mode
            reply = encode_ctrl_packet(
                CTRL_ROOM_INFO,
                {
                    "v": 1,
                    "room_id": self._room_id,
                    "room_name": self.cfg.room_name,
                    "has_password": bool(self.cfg.password),
                    "is_visible": True,
                    "nonce": nonce,
                    "host_name": self.cfg.nickname,
                    "host_device": self.cfg.device_model,
                    "host_platform": self._platform_id,
                    "peer_count": count,
                    "mode_hint": mode_hint,
                },
            )
            try:
                sock.sendto(reply, addr)
            except OSError:
                pass
            return

        if magic == CTRL_JOIN:
            req_room = str(payload.get("room_name") or "").strip()
            if req_room != self.cfg.room_name:
                ack = encode_ctrl_packet(
                    CTRL_JOIN_ACK,
                    {"ok": False, "error": f"Room '{req_room}' does not match hosted room '{self.cfg.room_name}'."},
                )
                try:
                    sock.sendto(ack, addr)
                except OSError:
                    pass
                return

            with self._lock:
                nonce = self._client_nonces.get(addr[0], self._host_nonce)
            proof = str(payload.get("proof") or "")
            if not verify_password_proof(self.cfg.room_name, self.cfg.password, nonce, proof):
                ack = encode_ctrl_packet(
                    CTRL_JOIN_ACK,
                    {"ok": False, "error": "Incorrect room password." if self.cfg.password else "Room verification failed."},
                )
                try:
                    sock.sendto(ack, addr)
                except OSError:
                    pass
                return

            pid = int(payload.get("peer_id") or 0) or (secrets.randbits(31) or 2)
            nick = str(payload.get("nickname") or addr[0]).strip()[:28]
            dev = str(payload.get("device_model") or "").strip()[:28]
            plat = normalize_platform_id(str(payload.get("platform") or ""), dev)
            with self._lock:
                self._peers[pid] = _PeerRecord(
                    peer_id=pid,
                    nickname=nick,
                    device_model=dev,
                    ip=addr[0],
                    addr=addr,
                    mode="voicechat",
                    is_host=False,
                    talking=True,
                    muted=False,
                    last_seen=now,
                    platform=plat,
                )
                self._add_event_locked(f"{nick} joined ({addr[0]})")
                roster, active_id, active_name = self._compute_host_roster_locked(now)
                self._sync_dirty = True
            ack = encode_ctrl_packet(
                CTRL_JOIN_ACK,
                {
                    "ok": True,
                    "room_id": self._room_id,
                    "room_name": self.cfg.room_name,
                    "has_password": bool(self.cfg.password),
                    "room_token": self._room_token.hex(),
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

        if magic == CTRL_PEER_SYNC:
            if str(payload.get("room_token") or "") != self._room_token.hex():
                return
            pid = int(payload.get("peer_id") or 0)
            if pid <= 0:
                return
            with self._lock:
                rec = self._peers.get(pid)
                if rec is None:
                    nick = str(payload.get("nickname") or addr[0]).strip()[:28]
                    dev = str(payload.get("device_model") or "").strip()[:28]
                    plat = normalize_platform_id(str(payload.get("platform") or ""), dev)
                    muted = bool(payload.get("muted", False))
                    self._peers[pid] = _PeerRecord(
                        peer_id=pid,
                        nickname=nick,
                        device_model=dev,
                        ip=addr[0],
                        addr=addr,
                        mode="voicechat",
                        is_host=False,
                        talking=not muted,
                        muted=muted,
                        last_seen=now,
                        platform=plat,
                    )
                    self._add_event_locked(f"{nick} re-synced ({addr[0]})")
                    self._sync_dirty = True
                else:
                    rec.addr = addr
                    rec.ip = addr[0]
                    rec.last_seen = now
                    rec.muted = bool(payload.get("muted", rec.muted))
                    rec.talking = not rec.muted
                    rec.mode = "voicechat"
                    if payload.get("nickname"):
                        rec.nickname = str(payload["nickname"])[:28]
                    if payload.get("platform"):
                        rec.platform = normalize_platform_id(str(payload.get("platform") or ""), rec.device_model)
            return

        if magic == CTRL_LEAVE:
            if str(payload.get("room_token") or "") != self._room_token.hex():
                return
            pid = int(payload.get("peer_id") or 0)
            with self._lock:
                removed = self._peers.pop(pid, None)
                self._rx_queues.pop(pid, None)
                if removed is not None:
                    self._add_event_locked(f"{removed.nickname} left")
                    self._sync_dirty = True
            self._sync_wake.set()

    def _handle_client_ctrl(self, magic: bytes, payload: dict):
        if magic == CTRL_PEER_SYNC:
            if str(payload.get("room_id") or "") != self._room_id:
                return
            self._apply_remote_peers(
                payload.get("peers") or [],
                int(payload.get("active_speaker_id") or 0),
                str(payload.get("active_speaker_name") or ""),
            )
        elif magic == CTRL_LEAVE:
            reason = str(payload.get("reason") or "Host closed the room.")
            with self._lock:
                self._state = "closed"
                self._status_msg = reason
                self._add_event_locked(reason)
            self._stop_event.set()
            self._sync_wake.set()

    def _sync_loop(self):
        sock = self._sock
        if sock is None:
            return
        while not self._stop_event.is_set():
            self._sync_wake.wait(timeout=0.55)
            self._sync_wake.clear()
            if self._stop_event.is_set():
                break
            now = time.monotonic()
            if self.cfg.role == "host":
                with self._lock:
                    expired = [
                        pid
                        for pid, rec in self._peers.items()
                        if not rec.is_host and (now - rec.last_seen) > self.PEER_TIMEOUT_SEC
                    ]
                    for pid in expired:
                        left = self._peers.pop(pid, None)
                        self._rx_queues.pop(pid, None)
                        if left is not None:
                            self._add_event_locked(f"{left.nickname} timed out")
                    me = self._peers.get(self._self_peer_id)
                    if me is not None:
                        me.talking = self._talking
                        me.muted = self._muted
                        me.mode = self.cfg.mode
                        me.level_db = self._mic_db
                        me.tx_packets = self._packets_tx
                        me.last_seen = now
                    roster, active_id, active_name = self._compute_host_roster_locked(now)
                    addrs = [p.addr for p in self._peers.values() if p.addr is not None]
                    self._sync_dirty = False
                pkt = encode_ctrl_packet(
                    CTRL_PEER_SYNC,
                    {
                        "room_id": self._room_id,
                        "room_name": self.cfg.room_name,
                        "peers": roster,
                        "active_speaker_id": active_id,
                        "active_speaker_name": active_name,
                    },
                )
                for dst in addrs:
                    try:
                        sock.sendto(pkt, dst)
                    except OSError:
                        pass
            else:
                if self._host_addr is not None and self._room_token:
                    with self._lock:
                        pkt = encode_ctrl_packet(
                            CTRL_PEER_SYNC,
                            {
                                "room_token": self._room_token.hex(),
                                "peer_id": self._self_peer_id,
                                "nickname": self.cfg.nickname,
                                "device_model": self.cfg.device_model,
                                "platform": self._platform_id,
                                "mode": self.cfg.mode,
                                "talking": self._talking,
                                "muted": self._muted,
                            },
                        )
                    try:
                        sock.sendto(pkt, self._host_addr)
                    except OSError:
                        pass

    def _has_termux_api_fallback(self) -> bool:
        return bool(shutil.which("termux-microphone-record") and shutil.which("ffmpeg"))

    def _reopen_capture(self, prev_cap, reason: str, force_backend: str | None = None):
        if prev_cap is not None:
            try:
                prev_cap.close()
            except Exception:  # noqa: BLE001
                pass
        self._capture = None
        backend_req = force_backend or self.cfg.backend
        with self._lock:
            self._add_event_locked(reason)
            self._status_msg = reason[:72]
        if self._stop_event.wait(0.25):
            return None
        try:
            new_cap = self._capture_factory(
                backend=backend_req,
                rate=VC_SAMPLE_RATE,
                channels=VC_CHANNELS,
                device=self.cfg.input_device,
            )
            self._capture = new_cap
            with self._lock:
                self._backend_name = new_cap.backend_name
                self._add_event_locked(f"Mic active ({new_cap.backend_name})")
                if self.cfg.role == "host":
                    self._status_msg = f"Hosting '{self.cfg.room_name}' on port {self.cfg.port}"
                else:
                    h_ip = self._host_addr[0] if self._host_addr else "?"
                    self._status_msg = f"Connected to '{self.cfg.room_name}' ({h_ip})"
            return new_cap
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._add_event_locked(f"Mic retry failed: {str(exc).splitlines()[0][:64]}")
            return None

    def _capture_loop(self):
        cap = self._capture
        sock = self._sock
        if cap is None or sock is None:
            return
        first_read = True
        zero_streak = 0
        termux_fallback_attempts = 0
        zero_frame = b"\x00" * VC_FRAME_BYTES

        while not self._stop_event.is_set():
            if cap is None:
                if self._stop_event.wait(0.6):
                    break
                cap = self._reopen_capture(None, "Reopening microphone...")
                first_read = True
                zero_streak = 0
                continue

            read_timeout = max(1.5, float(getattr(cap, "startup_timeout", 1.5))) if first_read else 1.5
            raw = cap.read_frame(timeout=read_timeout)
            first_read = False
            if self._stop_event.is_set():
                break
            if not raw:
                err_tail = cap.stderr_tail().strip() if hasattr(cap, "stderr_tail") else ""
                short_err = err_tail.splitlines()[-1].strip() if err_tail else ""
                cur_backend = str(getattr(cap, "backend_name", "") or "")
                use_fallback = None
                if (
                    self.cfg.backend == "auto"
                    and cur_backend in ("pulse", "sox", "ffmpeg")
                    and termux_fallback_attempts < 3
                    and self._has_termux_api_fallback()
                ):
                    use_fallback = "termux-api"
                    termux_fallback_attempts += 1
                msg = (
                    f"Mic {cur_backend} stalled ({short_err}); switching to {use_fallback or cur_backend}"
                    if short_err
                    else f"Mic {cur_backend or 'stream'} stalled; recovering..."
                )
                cap = self._reopen_capture(cap, msg, force_backend=use_fallback)
                first_read = True
                zero_streak = 0
                continue

            # Guard against Android PulseAudio module-sles-source emitting digital silence without RECORD_AUDIO
            if (
                isinstance(cap, CaptureStream)
                and cap.backend_name == "pulse"
                and self.cfg.backend == "auto"
                and termux_fallback_attempts < 3
                and self._has_termux_api_fallback()
            ):
                is_digital_silence = raw == zero_frame
                if not is_digital_silence and self._mic_db <= -59.0:
                    arr_chk = array.array("h")
                    arr_chk.frombytes(raw[: len(raw) - (len(raw) % 2)])
                    if sys.byteorder == "big":
                        arr_chk.byteswap()
                    is_digital_silence = all(-1 <= s <= 1 for s in arr_chk)
                if is_digital_silence:
                    zero_streak += 1
                    if zero_streak >= 150:
                        termux_fallback_attempts += 1
                        cap = self._reopen_capture(
                            cap,
                            "PulseAudio mic silent; switching to Termux:API",
                            force_backend="termux-api",
                        )
                        first_read = True
                        zero_streak = 0
                        continue
                else:
                    zero_streak = 0

            with self._lock:
                muted = self._muted
                gain_mult = db_to_gain(self._gain_db)
                gate_db = self.cfg.gate_db

            if muted:
                self._processor.reset()
                with self._lock:
                    self._mic_level = 0.0
                    self._mic_db = -60.0
                continue

            processed, level, peak_db, _wave, _spectrum = self._processor.process(
                raw,
                fmt_name="pcm16",
                channels=1,
                gain_mult=gain_mult,
                build_visualizer=False,
            )
            rms = self._processor.last_rms
            rms_db = max(-60.0, min(0.0, 20.0 * math.log10(rms))) if rms > 1e-4 else -60.0
            now = time.monotonic()
            if gate_db is not None and rms_db < gate_db:
                with self._lock:
                    self._mic_level = level * 0.25
                    self._mic_db = rms_db
                continue

            pkt = pack_vc_audio(
                self._room_token,
                self._self_peer_id,
                self._tx_seq,
                processed,
                sample_rate=VC_SAMPLE_RATE,
                channels=VC_CHANNELS,
                is_walkie=False,
            )
            self._tx_seq = (self._tx_seq + 1) & 0xFFFFFFFF

            if self.cfg.role == "host":
                with self._lock:
                    targets = [p.addr for p in self._peers.values() if p.addr is not None]
                    me = self._peers.get(self._self_peer_id)
                    if me is not None:
                        me.last_audio_at = now
                        me.level_db = rms_db
                        me.tx_packets = self._packets_tx + 1
                for dst in targets:
                    try:
                        sock.sendto(pkt, dst)
                    except OSError:
                        pass
            elif self._host_addr is not None:
                try:
                    sock.sendto(pkt, self._host_addr)
                except OSError:
                    pass

            with self._lock:
                self._packets_tx += 1
                self._mic_level = level
                self._mic_db = rms_db
                if peak_db >= self._mic_peak_hold_db or (now - self._mic_peak_at) > 2.0:
                    self._mic_peak_hold_db = peak_db
                    self._mic_peak_at = now

    def _mixer_loop(self):
        play = self._playback
        next_tick = time.monotonic()
        tail_frames = 0
        last_play_retry = 0.0
        zero_10ms = b"\x00" * VC_FRAME_BYTES
        silence_20ms = b"\x00" * (VC_FRAME_BYTES * 2)

        while not self._stop_event.is_set():
            next_tick += 0.020
            now = time.monotonic()
            wait = next_tick - now
            if wait > 0:
                self._stop_event.wait(timeout=wait)
                now = time.monotonic()
            elif wait < -0.04:
                next_tick = now

            if self._stop_event.is_set():
                break

            with self._lock:
                frames: list[bytes] = []
                for jb in self._rx_queues.values():
                    f1 = jb.pop(now=now)
                    if f1 is not None:
                        f2 = jb.pop(now=now)
                        frames.append(f1 + f2 if f2 is not None else f1 + zero_10ms)
                deafened = self._deafened
                vol = self._speaker_volume

            wrote_ok = True
            if frames and not deafened:
                mixed, db = mix_pcm16_frames(frames, volume=vol)
                if play is not None:
                    wrote_ok = bool(play.write(mixed))
                tail_frames = 35
                with self._lock:
                    self._speaker_db = db
            else:
                if tail_frames > 0 and not deafened and play is not None:
                    wrote_ok = bool(play.write(silence_20ms))
                    tail_frames -= 1
                with self._lock:
                    self._speaker_db = -60.0

            if not wrote_ok and (now - last_play_retry) >= 0.8 and not self._stop_event.is_set():
                last_play_retry = now
                if play is not None:
                    try:
                        play.close()
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    new_play = self._playback_factory(rate=VC_SAMPLE_RATE, channels=VC_CHANNELS, no_audio=self.cfg.no_audio)
                    play = new_play
                    self._playback = new_play
                    with self._lock:
                        self._playback_name = new_play.backend_name
                        self._add_event_locked(f"Output active ({new_play.backend_name})")
                except Exception as exc:  # noqa: BLE001
                    play = None
                    self._playback = None
                    with self._lock:
                        self._add_event_locked(f"Output retry failed: {str(exc).splitlines()[0][:48]}")
