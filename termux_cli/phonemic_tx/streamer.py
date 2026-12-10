"""Real-time audio capture, framing, UDP/TCP streaming, remote mute sync, and telemetry."""

from __future__ import annotations

from collections import deque
import math
import secrets
import socket
import threading
import time
from dataclasses import dataclass, field

from .audio_backends import WakeLockGuard, open_capture_stream
from .discovery import NetworkInterfaceInfo, get_local_interfaces
from .protocol import (
    CMD_PAUSE,
    CMD_PAUSE_AUTH,
    CMD_RESUME,
    CMD_RESUME_AUTH,
    CTRL_AUTH_SIZE,
    DEFAULT_PORT,
    FrameProcessor,
    build_silence_payload,
    build_tcp_chunk,
    build_udp_packet,
    convert_pcm16_to_target,
    db_to_gain,
    decode_stream_key,
    estimated_kbps,
    format_label,
    frame_payload_bytes,
    frame_samples,
    normalize_format_name,
    normalize_stream_key_hex,
    verify_auth_ctrl_cmd,
    wire_mode_label,
)


@dataclass
class StreamConfig:
    host: str
    port: int = DEFAULT_PORT
    transport: str = "udp"
    connection: str = "wifi"
    sample_rate: int = 48000
    format: str = "pcm16"
    channels: int = 1
    gain_db: float = 0.0
    backend: str = "auto"
    input_device: str = ""
    auto_reconnect: bool = True
    wakelock: bool = True
    receiver_version: str = ""
    mute_keepalive_sec: float = 0.8
    stream_key: str = ""


@dataclass
class TelemetrySnapshot:
    state: str = "starting"  # starting, connecting, streaming, muted, reconnecting, stopped, error
    status_message: str = "Initializing..."
    host: str = ""
    port: int = DEFAULT_PORT
    transport: str = "udp"
    connection: str = "wifi"
    wire_mode: str = "PM01"
    sample_rate: int = 48000
    format: str = "pcm16"
    format_label: str = "PCM 16-bit"
    channels: int = 1
    frame_samples: int = 480
    frame_bytes: int = 960
    estimated_kbps: int = 768
    gain_db: float = 0.0
    gain_mult: float = 1.0
    muted: bool = False
    remote_muted: bool = False
    auto_reconnect: bool = True
    backend_name: str = ""
    capture_source: str = ""
    capture_rate: int = 48000
    capture_channels: int = 1
    receiver_version: str = ""
    packets_sent: int = 0
    bytes_sent: int = 0
    packet_rate_hz: float = 0.0
    actual_kbps: float = 0.0
    packets_dropped: int = 0
    packets_suppressed: int = 0
    reconnects: int = 0
    recoveries: int = 0
    clips: int = 0
    uptime_sec: float = 0.0
    level: float = 0.0
    rms: float = 0.0
    rms_db: float = -60.0
    peak_db: float = -60.0
    peak_hold_db: float = -60.0
    waveform: list[float] = field(default_factory=lambda: [0.0] * 32)
    spectrum: list[float] = field(default_factory=lambda: [0.0] * 16)
    local_ips: list[NetworkInterfaceInfo] = field(default_factory=list)
    wakelock_active: bool = False
    last_event: str = ""
    events: list[str] = field(default_factory=list)


class MicStreamer:
    """Streams captured phone microphone audio to a PhoneMic PC Receiver over UDP or TCP."""

    def __init__(self, cfg: StreamConfig, capture_factory=open_capture_stream):
        self.cfg = cfg
        self.cfg.format = normalize_format_name(cfg.format)
        self.cfg.transport = "tcp" if str(cfg.transport).lower() == "tcp" else "udp"
        self.cfg.channels = 2 if int(cfg.channels) == 2 else 1
        self.cfg.gain_db = max(-12.0, min(12.0, float(cfg.gain_db)))
        self.cfg.stream_key = normalize_stream_key_hex(cfg.stream_key)
        self._stream_key_bytes = decode_stream_key(self.cfg.stream_key)

        self._capture_factory = capture_factory
        self._processor = FrameProcessor()
        self._wakelock = WakeLockGuard(enabled=cfg.wakelock)

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._retarget_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._active_sock = None
        self._active_capture = None

        self._muted = False
        self._remote_muted = False
        self._gain_db = self.cfg.gain_db
        self._state = "idle"
        self._status_msg = "Ready"
        self._backend_name = ""
        self._capture_source = ""
        self._capture_rate = self.cfg.sample_rate
        self._capture_channels = self.cfg.channels
        self._packets_sent = 0
        self._bytes_sent = 0
        self._packet_rate = 0.0
        self._actual_kbps = 0.0
        self._packets_dropped = 0
        self._packets_suppressed = 0
        self._reconnects = 0
        self._recoveries = 0
        self._clips = 0
        self._started_at = 0.0
        self._last_event = ""
        self._events: deque[str] = deque(maxlen=6)
        self._level = 0.0
        self._rms = 0.0
        self._rms_db = -60.0
        self._peak_db = -60.0
        self._peak_hold_db = -60.0
        self._peak_hold_at = 0.0
        self._waveform = [0.0] * 32
        self._spectrum = [0.0] * 16
        self._local_ips = get_local_interfaces()

    def _record_event_locked(self, text: str):
        if not text:
            return
        self._last_event = text
        stamp = time.strftime("%H:%M:%S")
        self._events.append(f"{stamp} {text}")

    @property
    def is_running(self) -> bool:
        t = self._thread
        return bool(t is not None and t.is_alive())

    def start(self):
        if self.is_running:
            return
        self._stop_event.clear()
        self._retarget_event.clear()
        self._wakelock.acquire()
        with self._lock:
            self._state = "starting"
            self._status_msg = "Opening microphone..."
            self._started_at = time.monotonic()
            self._local_ips = get_local_interfaces()
            self._record_event_locked(f"Starting {self.cfg.transport.upper()} stream -> {self.cfg.host}:{self.cfg.port}")
        self._thread = threading.Thread(target=self._run_loop, name="PhoneMic-TermuxStream", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0):
        self._stop_event.set()
        self._close_active_io()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=timeout)
        self._wakelock.release()
        with self._lock:
            self._state = "stopped"
            self._status_msg = "Stopped"
            self._packet_rate = 0.0
            self._actual_kbps = 0.0
            self._level = 0.0
            self._rms = 0.0
            self._rms_db = -60.0
            self._peak_db = -60.0

    def _close_active_io(self):
        sock = self._active_sock
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        cap = self._active_capture
        if cap is not None:
            try:
                cap.close()
            except Exception:
                pass

    def set_muted(self, flag: bool, remote: bool = False):
        with self._lock:
            self._muted = bool(flag)
            self._remote_muted = bool(flag) if remote else False
            tag = "Muted by PC receiver" if (flag and remote) else ("Muted" if flag else "Live")
            self._record_event_locked(tag)
            if self._state in ("streaming", "muted"):
                self._state = "muted" if flag else "streaming"
                self._status_msg = tag
            if flag:
                self._level = 0.0
                self._rms = 0.0
                self._rms_db = -60.0
                self._peak_db = -60.0
                self._waveform = [0.0] * 32
                self._spectrum = [0.0] * 16

    def toggle_mute(self) -> bool:
        with self._lock:
            nxt = not self._muted
        self.set_muted(nxt, remote=False)
        return nxt

    def set_gain_db(self, db: float) -> float:
        clamped = max(-12.0, min(12.0, round(float(db), 1)))
        with self._lock:
            self._gain_db = clamped
            self.cfg.gain_db = clamped
            self._record_event_locked(f"Gain {clamped:+.1f} dB")
        return clamped

    def step_gain_db(self, delta: float) -> float:
        with self._lock:
            cur = self._gain_db
        return self.set_gain_db(cur + delta)

    def reset_stats(self):
        with self._lock:
            self._packets_sent = 0
            self._bytes_sent = 0
            self._packets_dropped = 0
            self._packets_suppressed = 0
            self._reconnects = 0
            self._recoveries = 0
            self._clips = 0
            self._packet_rate = 0.0
            self._actual_kbps = 0.0
            self._peak_hold_db = -60.0
            self._peak_hold_at = 0.0
            self._started_at = time.monotonic()
            self._record_event_locked("Statistics cleared")

    def retarget(self, host: str, port: int | None = None, receiver_version: str = ""):
        with self._lock:
            self.cfg.host = host.strip()
            if port is not None:
                self.cfg.port = int(port)
            if receiver_version:
                self.cfg.receiver_version = receiver_version
            self._record_event_locked(f"Target switched to {self.cfg.host}:{self.cfg.port}")
        self._retarget_event.set()
        sock = self._active_sock
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def post_event(self, text: str):
        with self._lock:
            self._record_event_locked(text)

    def snapshot(self) -> TelemetrySnapshot:
        with self._lock:
            now = time.monotonic()
            uptime = (now - self._started_at) if self._started_at else 0.0
            if (now - self._peak_hold_at) > 2.2:
                self._peak_hold_db = max(self._peak_db, self._peak_hold_db - 1.5)
            return TelemetrySnapshot(
                state=self._state,
                status_message=self._status_msg,
                host=self.cfg.host,
                port=self.cfg.port,
                transport=self.cfg.transport,
                connection=self.cfg.connection,
                wire_mode=wire_mode_label(self.cfg.transport, self.cfg.sample_rate, self.cfg.channels, self.cfg.format, self.cfg.stream_key),
                sample_rate=self.cfg.sample_rate,
                format=self.cfg.format,
                format_label=format_label(self.cfg.format),
                channels=self.cfg.channels,
                frame_samples=frame_samples(self.cfg.sample_rate),
                frame_bytes=frame_payload_bytes(self.cfg.sample_rate, self.cfg.channels, self.cfg.format),
                estimated_kbps=estimated_kbps(self.cfg.sample_rate, self.cfg.channels, self.cfg.format),
                gain_db=self._gain_db,
                gain_mult=db_to_gain(self._gain_db),
                muted=self._muted,
                remote_muted=self._remote_muted,
                auto_reconnect=self.cfg.auto_reconnect,
                backend_name=self._backend_name,
                capture_source=self._capture_source,
                capture_rate=self._capture_rate,
                capture_channels=self._capture_channels,
                receiver_version=self.cfg.receiver_version,
                packets_sent=self._packets_sent,
                bytes_sent=self._bytes_sent,
                packet_rate_hz=self._packet_rate,
                actual_kbps=self._actual_kbps,
                packets_dropped=self._packets_dropped,
                packets_suppressed=self._packets_suppressed,
                reconnects=self._reconnects,
                recoveries=self._recoveries,
                clips=self._clips,
                uptime_sec=uptime,
                level=self._level,
                rms=self._rms,
                rms_db=self._rms_db,
                peak_db=self._peak_db,
                peak_hold_db=self._peak_hold_db,
                waveform=list(self._waveform),
                spectrum=list(self._spectrum),
                local_ips=list(self._local_ips),
                wakelock_active=self._wakelock.active,
                last_event=self._last_event,
                events=list(self._events),
            )

    def _open_capture(self):
        cap = self._capture_factory(
            backend=self.cfg.backend,
            rate=self.cfg.sample_rate,
            channels=self.cfg.channels,
            device=self.cfg.input_device,
        )
        self._active_capture = cap
        with self._lock:
            self._backend_name = cap.backend_name
            self._capture_source = cap.source_label
            self._capture_rate = int(getattr(cap, "hw_rate", cap.rate))
            self._capture_channels = int(getattr(cap, "hw_channels", cap.channels))
        return cap

    def _run_loop(self):
        cap = None
        backoff = 1.0
        attempt = 0
        try:
            cap = self._open_capture()
            while not self._stop_event.is_set():
                self._retarget_event.clear()
                attempt_start = time.monotonic()
                clean, err_msg, cap = self._stream_session(cap)
                if self._stop_event.is_set():
                    break
                if self._retarget_event.is_set():
                    backoff = 1.0
                    attempt = 0
                    continue
                if clean or not self.cfg.auto_reconnect:
                    if err_msg:
                        with self._lock:
                            self._state = "error"
                            self._status_msg = err_msg
                            self._record_event_locked(err_msg)
                    break

                if time.monotonic() - attempt_start > 5.0:
                    backoff = 1.0
                    attempt = 0
                attempt += 1
                with self._lock:
                    self._reconnects += 1
                    self._packets_dropped += 1
                    self._state = "reconnecting"
                    self._status_msg = f"Reconnecting in {int(backoff)}s (#{attempt})"
                    if err_msg:
                        self._record_event_locked(err_msg)
                if self._stop_event.wait(backoff):
                    break
                backoff = min(10.0, backoff * 2.0)
                if cap is None:
                    cap = self._open_capture()
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._state = "error"
                self._status_msg = str(exc)
                self._record_event_locked(str(exc))
        finally:
            if cap is not None:
                try:
                    cap.close()
                except Exception:
                    pass
            self._active_capture = None
            self._active_sock = None
            self._wakelock.release()

    def _spawn_ctrl_listener(self, sock: socket.socket, use_tcp: bool, target_ip: str, done_evt: threading.Event):
        key_bytes = self._stream_key_bytes

        def _loop():
            buf = bytearray()
            last_ctrl_seq = 0
            while not done_evt.is_set() and not self._stop_event.is_set():
                try:
                    if use_tcp:
                        chunk = sock.recv(128)
                        if not chunk:
                            break
                        buf.extend(chunk)
                        if key_bytes:
                            while len(buf) >= CTRL_AUTH_SIZE:
                                pkt = bytes(buf[:CTRL_AUTH_SIZE])
                                res = verify_auth_ctrl_cmd(pkt, key_bytes, last_ctrl_seq)
                                if res is not None:
                                    magic, seq = res
                                    last_ctrl_seq = seq
                                    if magic == CMD_PAUSE_AUTH:
                                        self.set_muted(True, remote=True)
                                    elif magic == CMD_RESUME_AUTH:
                                        self.set_muted(False, remote=False)
                                    del buf[:CTRL_AUTH_SIZE]
                                else:
                                    idx_p = buf.find(CMD_PAUSE_AUTH, 1)
                                    idx_r = buf.find(CMD_RESUME_AUTH, 1)
                                    cands = [i for i in (idx_p, idx_r) if i > 0]
                                    del buf[: min(cands) if cands else CTRL_AUTH_SIZE]
                        else:
                            while len(buf) >= 4:
                                tok = bytes(buf[:4])
                                del buf[:4]
                                if tok == CMD_PAUSE:
                                    self.set_muted(True, remote=True)
                                elif tok == CMD_RESUME:
                                    self.set_muted(False, remote=False)
                    else:
                        data, addr = sock.recvfrom(128)
                        if target_ip and addr[0] != target_ip:
                            continue
                        if key_bytes:
                            res = verify_auth_ctrl_cmd(data, key_bytes, last_ctrl_seq)
                            if res is not None:
                                magic, seq = res
                                last_ctrl_seq = seq
                                if magic == CMD_PAUSE_AUTH:
                                    self.set_muted(True, remote=True)
                                elif magic == CMD_RESUME_AUTH:
                                    self.set_muted(False, remote=False)
                        elif len(data) >= 4:
                            tok = data[:4]
                            if tok == CMD_PAUSE:
                                self.set_muted(True, remote=True)
                            elif tok == CMD_RESUME:
                                self.set_muted(False, remote=False)
                except socket.timeout:
                    continue
                except OSError:
                    break

        t = threading.Thread(target=_loop, daemon=True)
        t.start()
        return t

    def _stream_session(self, cap):
        host = self.cfg.host.strip()
        port = int(self.cfg.port)
        use_tcp = self.cfg.transport == "tcp"
        sock = None
        ctrl_done = threading.Event()
        ctrl_thread = None

        try:
            resolved_ip = socket.gethostbyname(host)
            with self._lock:
                self._state = "connecting"
                self._status_msg = f"Connecting ({self.cfg.transport.upper()}) to {host}:{port}..."

            if use_tcp:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                sock.settimeout(4.0)
                sock.connect((resolved_ip, port))
                sock.settimeout(0.2)
            else:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.settimeout(0.2)
            self._active_sock = sock

            ctrl_thread = self._spawn_ctrl_listener(sock, use_tcp, resolved_ip, ctrl_done)

            with self._lock:
                self._state = "muted" if self._muted else "streaming"
                self._status_msg = "Muted" if self._muted else f"Streaming ({self.cfg.transport.upper()})"
                self._record_event_locked(f"Connected ({self.cfg.transport.upper()}) -> {resolved_ip}:{port}")

            silence = build_silence_payload(self.cfg.sample_rate, self.cfg.channels, self.cfg.format)
            epoch = (secrets.randbits(32) or 1) if self._stream_key_bytes else 0
            seq = 0
            pkts_in_win = 0
            bytes_in_win = 0
            win_start = time.monotonic()
            last_viz = 0.0
            last_keepalive = 0.0
            was_muted = False
            stall_count = 0
            got_first_frame = False

            while not self._stop_event.is_set() and not self._retarget_event.is_set():
                with self._lock:
                    muted = self._muted
                    gain_db = self._gain_db
                gain_mult = db_to_gain(gain_db)

                if muted:
                    now = time.monotonic()
                    drained = cap.read_frame(timeout=0.04)
                    if not drained:
                        time.sleep(0.02)

                    keepalive_interval = max(0.0, float(self.cfg.mute_keepalive_sec))
                    send_keepalive = False
                    if not was_muted:
                        # Single silence frame on mute transition so receiver clears buffer cleanly
                        send_keepalive = True
                        was_muted = True
                    elif keepalive_interval > 0.0 and (now - last_keepalive) >= keepalive_interval:
                        send_keepalive = True

                    if send_keepalive:
                        pkt = (
                            build_tcp_chunk(
                                seq,
                                self.cfg.sample_rate,
                                self.cfg.channels,
                                self.cfg.format,
                                silence,
                                stream_key=self._stream_key_bytes,
                                epoch=epoch,
                            )
                            if use_tcp
                            else build_udp_packet(
                                seq,
                                self.cfg.sample_rate,
                                self.cfg.channels,
                                self.cfg.format,
                                silence,
                                stream_key=self._stream_key_bytes,
                                epoch=epoch,
                            )
                        )
                        seq = (seq + 1) & 0xFFFFFFFF
                        if use_tcp:
                            sock.sendall(pkt)
                        else:
                            sock.sendto(pkt, (resolved_ip, port))
                        last_keepalive = now
                        with self._lock:
                            self._packets_sent += 1
                            self._bytes_sent += len(pkt)
                    else:
                        with self._lock:
                            self._packets_suppressed += 1

                    with self._lock:
                        self._packet_rate = 0.0
                        self._actual_kbps = 0.0
                        self._level = 0.0
                        self._rms = 0.0
                        self._rms_db = -60.0
                        self._peak_db = -60.0
                        self._waveform = [0.0] * 32
                        self._spectrum = [0.0] * 16
                    win_start = now
                    pkts_in_win = 0
                    bytes_in_win = 0
                    continue
                was_muted = False

                frame_timeout = 1.5 if got_first_frame else max(1.5, float(getattr(cap, "startup_timeout", 1.5)))
                raw = cap.read_frame(timeout=frame_timeout)
                if not raw:
                    stall_count += 1
                    err_tail = cap.stderr_tail()
                    with self._lock:
                        self._packets_dropped += 1
                        self._recoveries += 1
                        self._record_event_locked(
                            f"Recovering capture ({err_tail})" if err_tail else "Recovering capture input..."
                        )
                    cap.close()
                    cap = None
                    got_first_frame = False
                    if self._stop_event.wait(0.2):
                        return True, "", None
                    cap = self._open_capture()
                    if stall_count >= 5:
                        return False, "Audio capture stalled repeatedly", cap
                    continue
                stall_count = 0
                got_first_frame = True

                payload = convert_pcm16_to_target(
                    raw,
                    src_rate=cap.rate,
                    src_channels=cap.channels,
                    dst_rate=self.cfg.sample_rate,
                    dst_channels=self.cfg.channels,
                    dst_format=self.cfg.format,
                )

                now = time.monotonic()
                want_viz = (now - last_viz) >= 0.065
                processed, level, peak_db, wave, spec = self._processor.process(
                    payload,
                    fmt_name=self.cfg.format,
                    channels=self.cfg.channels,
                    gain_mult=gain_mult,
                    build_visualizer=want_viz,
                )
                if want_viz:
                    last_viz = now

                pkt = (
                    build_tcp_chunk(
                        seq,
                        self.cfg.sample_rate,
                        self.cfg.channels,
                        self.cfg.format,
                        processed,
                        stream_key=self._stream_key_bytes,
                        epoch=epoch,
                    )
                    if use_tcp
                    else build_udp_packet(
                        seq,
                        self.cfg.sample_rate,
                        self.cfg.channels,
                        self.cfg.format,
                        processed,
                        stream_key=self._stream_key_bytes,
                        epoch=epoch,
                    )
                )
                seq = (seq + 1) & 0xFFFFFFFF

                if use_tcp:
                    sock.sendall(pkt)
                else:
                    sock.sendto(pkt, (resolved_ip, port))

                pkts_in_win += 1
                bytes_in_win += len(pkt)
                elapsed = now - win_start
                rms_val = self._processor.last_rms
                rms_db = max(-60.0, 20.0 * math.log10(rms_val)) if rms_val > 1e-4 else -60.0
                clipped = level >= 0.995
                with self._lock:
                    self._packets_sent += 1
                    self._bytes_sent += len(pkt)
                    self._level = level
                    self._rms = rms_val
                    self._rms_db = rms_db
                    self._peak_db = peak_db
                    if peak_db >= self._peak_hold_db:
                        self._peak_hold_db = peak_db
                        self._peak_hold_at = now
                    if clipped:
                        self._clips += 1
                    if want_viz:
                        self._waveform = wave
                        self._spectrum = spec
                    if elapsed >= 0.5:
                        self._packet_rate = pkts_in_win / elapsed
                        self._actual_kbps = (bytes_in_win * 8.0) / (elapsed * 1000.0)
                        pkts_in_win = 0
                        bytes_in_win = 0
                        win_start = now

            return True, "", cap
        except Exception as exc:  # noqa: BLE001
            if self._stop_event.is_set() or self._retarget_event.is_set():
                return True, "", cap
            return False, str(exc), cap
        finally:
            ctrl_done.set()
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            self._active_sock = None
            if ctrl_thread is not None:
                ctrl_thread.join(timeout=0.4)
