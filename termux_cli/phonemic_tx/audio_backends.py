"""Ranked Termux/Linux audio capture backends, device discovery, WakeLock, and setup advisor."""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
from dataclasses import dataclass, field

from .protocol import frame_samples

BACKEND_ORDER = ("pulse", "sox", "ffmpeg", "sounddevice")


@dataclass(frozen=True)
class CaptureDevice:
    backend: str
    device_id: str
    name: str
    channels: int = 1
    default_rate: int = 48000
    is_default: bool = False
    note: str = ""


@dataclass(frozen=True)
class BackendStatus:
    name: str
    label: str
    available: bool
    ready: bool
    reason: str
    devices: tuple[CaptureDevice, ...] = ()
    install_hint: str = ""


@dataclass
class EnvironmentReport:
    is_termux: bool
    platform: str
    python_version: str
    termux_version: str
    android_release: str
    device_model: str
    binaries: dict[str, bool]
    backends: list[BackendStatus]
    preferred_backend: str | None
    has_termux_api_mic: bool
    has_wakelock: bool
    termux_audio_info: dict | None = None
    termux_battery: dict | None = None
    notes: list[str] = field(default_factory=list)


def is_termux_env() -> bool:
    prefix = os.environ.get("PREFIX", "")
    return bool(
        os.environ.get("TERMUX_VERSION")
        or "com.termux" in prefix
        or os.path.isdir("/data/data/com.termux/files/usr")
    )


def _run_quick(cmd: list[str], timeout: float = 2.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except Exception as exc:  # noqa: BLE001
        return 1, "", str(exc)


def _getprop(prop: str) -> str:
    if not shutil.which("getprop"):
        return ""
    rc, out, _ = _run_quick(["getprop", prop], timeout=1.0)
    return out.strip() if rc == 0 else ""


def _parse_json_tool(cmd: str) -> dict | None:
    if not shutil.which(cmd):
        return None
    rc, out, _ = _run_quick([cmd], timeout=2.5)
    if rc != 0 or not out.strip():
        return None
    try:
        data = json.loads(out)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _ensure_pulse_daemon(auto_start: bool = True) -> tuple[bool, str]:
    if not shutil.which("pactl"):
        return False, "pactl not found"
    rc, out, err = _run_quick(["pactl", "info"], timeout=2.0)
    if rc == 0:
        return True, "PulseAudio daemon running"
    if not auto_start or not shutil.which("pulseaudio"):
        detail = (err or out or "PulseAudio daemon not running").strip().splitlines()[0] if (err or out) else "daemon stopped"
        return False, detail

    # On Termux, OpenSL ES mic capture requires module-sles-source
    attempts = (
        ["pulseaudio", "--start", "--load=module-sles-source", "--exit-idle-time=-1"],
        ["pulseaudio", "--start", "--exit-idle-time=-1"],
    )
    for cmd in attempts:
        _run_quick(cmd, timeout=3.0)
        rc2, _, err2 = _run_quick(["pactl", "info"], timeout=2.0)
        if rc2 == 0:
            return True, "PulseAudio daemon started"
        err = err2
    detail = (err or "Could not start PulseAudio").strip().splitlines()[0]
    return False, detail


def _list_pulse_sources() -> list[CaptureDevice]:
    rc, out, _ = _run_quick(["pactl", "list", "short", "sources"], timeout=2.0)
    if rc != 0 or not out.strip():
        return []
    devices: list[CaptureDevice] = []
    non_monitors: list[CaptureDevice] = []
    for line in out.splitlines():
        cols = line.split("\t")
        if len(cols) < 2:
            cols = line.split()
        if len(cols) < 2:
            continue
        name = cols[1].strip()
        spec = " ".join(cols[3:5]) if len(cols) >= 4 else ""
        is_mon = name.endswith(".monitor")
        note = "output monitor (loopback)" if is_mon else "microphone source"
        if spec:
            note = f"{note} ({spec})"
        dev = CaptureDevice(
            backend="pulse",
            device_id=name,
            name=name,
            channels=1,
            default_rate=48000,
            is_default=False,
            note=note,
        )
        devices.append(dev)
        if not is_mon:
            non_monitors.append(dev)
    if non_monitors:
        first = non_monitors[0]
        replaced = CaptureDevice(
            backend=first.backend,
            device_id=first.device_id,
            name=first.name,
            channels=first.channels,
            default_rate=first.default_rate,
            is_default=True,
            note=first.note,
        )
        return [replaced if d.device_id == first.device_id else d for d in non_monitors] + [
            d for d in devices if d.device_id != first.device_id and d.device_id.endswith(".monitor")
        ]
    return devices


def _probe_sounddevice_inputs() -> tuple[bool, str, list[CaptureDevice]]:
    try:
        import sounddevice as sd
    except Exception as exc:  # noqa: BLE001
        return False, str(exc), []
    try:
        devs = sd.query_devices()
        default_in = None
        try:
            default_pair = sd.default.device
            if isinstance(default_pair, (list, tuple)) and len(default_pair) >= 1:
                default_in = default_pair[0]
        except Exception:
            pass
        out: list[CaptureDevice] = []
        for idx, info in enumerate(devs):
            max_in = int(info.get("max_input_channels", 0) or 0)
            if max_in <= 0:
                continue
            out.append(
                CaptureDevice(
                    backend="sounddevice",
                    device_id=str(idx),
                    name=str(info.get("name", f"Input {idx}")),
                    channels=min(2, max_in),
                    default_rate=int(round(float(info.get("default_samplerate", 48000) or 48000))),
                    is_default=(idx == default_in),
                    note=f"{max_in} ch input",
                )
            )
        if not out:
            return False, "No PortAudio input devices exposed", []
        return True, f"{len(out)} PortAudio input device(s)", out
    except Exception as exc:  # noqa: BLE001
        return False, str(exc), []


def inspect_environment(auto_start_pulse: bool = False, include_termux_telemetry: bool = True) -> EnvironmentReport:
    """Inspect Termux/Linux audio tools and rank available live capture backends."""
    termux = is_termux_env()
    bins = {
        name: bool(shutil.which(name))
        for name in (
            "parec",
            "pactl",
            "pulseaudio",
            "rec",
            "sox",
            "ffmpeg",
            "termux-microphone-record",
            "termux-wake-lock",
            "termux-audio-info",
            "termux-battery-status",
        )
    }

    backends: list[BackendStatus] = []

    # 1. PulseAudio (parec)
    if bins["parec"]:
        pulse_ok, pulse_msg = _ensure_pulse_daemon(auto_start=auto_start_pulse)
        sources = _list_pulse_sources() if pulse_ok else []
        mic_sources = [d for d in sources if not d.device_id.endswith(".monitor")]
        if pulse_ok and mic_sources:
            reason = f"Ready ({len(mic_sources)} mic source(s))"
            ready = True
        elif pulse_ok:
            reason = "PulseAudio running, but no mic source reported (check Android Mic permission / module-sles-source)"
            ready = True
        else:
            reason = f"parec found, {pulse_msg}"
            ready = False
        backends.append(
            BackendStatus(
                name="pulse",
                label="PulseAudio (parec)",
                available=True,
                ready=ready,
                reason=reason,
                devices=tuple(sources),
                install_hint='pkg install pulseaudio && pulseaudio --start --load="module-sles-source" --exit-idle-time=-1',
            )
        )
    else:
        backends.append(
            BackendStatus(
                name="pulse",
                label="PulseAudio (parec)",
                available=False,
                ready=False,
                reason="parec not installed",
                install_hint='pkg install pulseaudio && pulseaudio --start --load="module-sles-source" --exit-idle-time=-1',
            )
        )

    # 2. SoX (rec / sox)
    sox_bin = "rec" if bins["rec"] else ("sox" if bins["sox"] else "")
    if sox_bin:
        backends.append(
            BackendStatus(
                name="sox",
                label=f"SoX ({sox_bin})",
                available=True,
                ready=True,
                reason=f"Ready via `{sox_bin}` raw pipe",
                devices=(CaptureDevice("sox", "default", "SoX Default Input", channels=2, default_rate=48000, is_default=True),),
                install_hint="pkg install sox",
            )
        )
    else:
        backends.append(
            BackendStatus(
                name="sox",
                label="SoX (rec / sox)",
                available=False,
                ready=False,
                reason="rec/sox not installed",
                install_hint="pkg install sox",
            )
        )

    # 3. FFmpeg
    if bins["ffmpeg"]:
        pulse_ok = backends[0].ready
        ff_src = "pulse" if (termux or pulse_ok or bins["parec"]) else "alsa"
        backends.append(
            BackendStatus(
                name="ffmpeg",
                label="FFmpeg",
                available=True,
                ready=pulse_ok or not termux,
                reason=f"Ready via `{ff_src}` input" if (pulse_ok or not termux) else "ffmpeg found, waiting for PulseAudio source",
                devices=(CaptureDevice("ffmpeg", "default", f"FFmpeg ({ff_src})", channels=2, default_rate=48000, is_default=True),),
                install_hint="pkg install ffmpeg pulseaudio",
            )
        )
    else:
        backends.append(
            BackendStatus(
                name="ffmpeg",
                label="FFmpeg",
                available=False,
                ready=False,
                reason="ffmpeg not installed",
                install_hint="pkg install ffmpeg pulseaudio",
            )
        )

    # 4. PortAudio / sounddevice
    sd_ok, sd_msg, sd_devs = _probe_sounddevice_inputs()
    backends.append(
        BackendStatus(
            name="sounddevice",
            label="PortAudio (sounddevice)",
            available=sd_ok,
            ready=sd_ok,
            reason=sd_msg if sd_ok else f"Unavailable ({sd_msg})",
            devices=tuple(sd_devs),
            install_hint="pkg install portaudio && pip install sounddevice",
        )
    )

    preferred = next((b.name for b in backends if b.ready), None)
    if preferred is None:
        preferred = next((b.name for b in backends if b.available), None)

    notes: list[str] = []
    if bins["termux-microphone-record"]:
        notes.append(
            "Termux:API `termux-microphone-record` is installed, but it writes compressed files rather than live 10 ms PCM pipes; "
            "PulseAudio (`parec`) or SoX is strongly recommended for real-time PhoneMic streaming."
        )
    if termux and preferred is None:
        notes.append("Grant Android Microphone permission to Termux in Android Settings -> Apps -> Termux -> Permissions.")

    audio_info = _parse_json_tool("termux-audio-info") if include_termux_telemetry and bins["termux-audio-info"] else None
    battery_info = _parse_json_tool("termux-battery-status") if include_termux_telemetry and bins["termux-battery-status"] else None

    return EnvironmentReport(
        is_termux=termux,
        platform=sys.platform,
        python_version=sys.version.split()[0],
        termux_version=os.environ.get("TERMUX_VERSION", ""),
        android_release=_getprop("ro.build.version.release"),
        device_model=_getprop("ro.product.model"),
        binaries=bins,
        backends=backends,
        preferred_backend=preferred,
        has_termux_api_mic=bins["termux-microphone-record"],
        has_wakelock=bins["termux-wake-lock"],
        termux_audio_info=audio_info,
        termux_battery=battery_info,
        notes=notes,
    )


def format_backend_advice(report: EnvironmentReport | None = None) -> str:
    """Return clear setup suggestions when no live audio capture backend is usable."""
    rep = report or inspect_environment(auto_start_pulse=False, include_termux_telemetry=False)
    lines = [
        "No ready live microphone capture backend was detected.",
        "",
        "Recommended Termux backends (ranked best to fallback):",
        "  1. PulseAudio (Recommended - lowest latency, native OpenSL ES mic):",
        "       pkg update && pkg install pulseaudio",
        '       pulseaudio --start --load="module-sles-source" --exit-idle-time=-1',
        "  2. SoX (Lightweight fallback pipe):",
        "       pkg install sox pulseaudio",
        "  3. FFmpeg (Alternative stream capture):",
        "       pkg install ffmpeg pulseaudio",
        "  4. Python sounddevice (PortAudio):",
        "       pkg install portaudio && pip install sounddevice",
    ]
    if rep.has_termux_api_mic:
        lines.extend([
            "",
            "Note: `termux-microphone-record` (Termux:API) is detected, which only writes",
            "encoded audio files instead of real-time 10 ms PCM stdout pipes.",
            "Install `pulseaudio` above for true low-latency PhoneMic streaming.",
        ])
    else:
        lines.extend([
            "",
            "Optional Termux:API enhancements (for wake-lock & hardware info):",
            "  Install the Termux:API Android app, then run: pkg install termux-api",
        ])
    if rep.is_termux:
        lines.extend([
            "",
            "Also verify: Android Settings -> Apps -> Termux -> Permissions -> Microphone = Allow.",
        ])
    return "\n".join(lines)


class WakeLockGuard:
    """Best-effort Termux wake-lock helper to prevent CPU sleep while streaming."""

    def __init__(self, enabled: bool = True):
        self.enabled = bool(enabled)
        self.active = False

    def acquire(self) -> bool:
        if not self.enabled or not shutil.which("termux-wake-lock"):
            self.active = False
            return False
        rc, _, _ = _run_quick(["termux-wake-lock"], timeout=2.0)
        self.active = rc == 0
        return self.active

    def release(self):
        if not self.active:
            return
        if shutil.which("termux-wake-unlock"):
            _run_quick(["termux-wake-unlock"], timeout=2.0)
        self.active = False


class CaptureStream:
    """Uniform 10 ms raw s16le PCM capture stream backed by subprocess pipe or sounddevice."""

    def __init__(
        self,
        backend_name: str,
        source_label: str,
        rate: int,
        channels: int,
        proc: subprocess.Popen | None = None,
        sd_stream=None,
        sd_queue: queue.Queue | None = None,
    ):
        self.backend_name = backend_name
        self.source_label = source_label
        self.rate = int(rate)
        self.channels = 2 if int(channels) == 2 else 1
        self.frame_bytes = frame_samples(self.rate) * self.channels * 2
        self._proc = proc
        self._sd_stream = sd_stream
        self._sd_queue = sd_queue
        self._buf = bytearray()
        self._closed = False

    def read_frame(self, timeout: float = 1.5) -> bytes:
        if self._closed:
            return b""
        if self._sd_queue is not None:
            while len(self._buf) < self.frame_bytes and not self._closed:
                try:
                    chunk = self._sd_queue.get(timeout=timeout)
                except queue.Empty:
                    return b""
                if chunk is None:
                    return b""
                self._buf.extend(chunk)
            if len(self._buf) < self.frame_bytes:
                return b""
            out = bytes(self._buf[: self.frame_bytes])
            del self._buf[: self.frame_bytes]
            return out

        assert self._proc is not None and self._proc.stdout is not None
        stdout = self._proc.stdout
        while len(self._buf) < self.frame_bytes and not self._closed:
            need = self.frame_bytes - len(self._buf)
            chunk = stdout.read(need)
            if not chunk:
                return b""
            self._buf.extend(chunk)
        out = bytes(self._buf[: self.frame_bytes])
        del self._buf[: self.frame_bytes]
        return out

    def stderr_tail(self) -> str:
        if self._proc is None or self._proc.stderr is None:
            return ""
        try:
            data = self._proc.stderr.read()
            if isinstance(data, bytes):
                return data.decode("utf-8", errors="ignore").strip()
            return str(data).strip()
        except Exception:
            return ""

    def close(self):
        self._closed = True
        if self._sd_stream is not None:
            try:
                self._sd_stream.stop()
            except Exception:
                pass
            try:
                self._sd_stream.close()
            except Exception:
                pass
            self._sd_stream = None
        if self._sd_queue is not None:
            try:
                self._sd_queue.put_nowait(None)
            except Exception:
                pass
        if self._proc is not None:
            proc = self._proc
            self._proc = None
            try:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            for pipe in (proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass


def _select_pulse_source(preferred: str, sources: list[CaptureDevice]) -> str:
    if preferred:
        return preferred
    non_mon = [d.device_id for d in sources if not d.device_id.endswith(".monitor")]
    if non_mon:
        return non_mon[0]
    return ""


def open_capture_stream(
    backend: str = "auto",
    rate: int = 48000,
    channels: int = 1,
    device: str = "",
) -> CaptureStream:
    """Open the highest-ranked available live audio capture backend."""
    backend_req = (backend or "auto").strip().lower()
    if backend_req != "auto" and backend_req not in BACKEND_ORDER:
        raise ValueError(f"Unknown backend '{backend}'. Choose from: auto, {', '.join(BACKEND_ORDER)}")

    order = BACKEND_ORDER if backend_req == "auto" else (backend_req,)
    errors: list[str] = []
    ch = 2 if int(channels) == 2 else 1
    rate = int(rate)

    for cand in order:
        if cand == "pulse":
            if not shutil.which("parec"):
                errors.append("pulse: parec not installed")
                continue
            ok, msg = _ensure_pulse_daemon(auto_start=True)
            if not ok:
                errors.append(f"pulse: {msg}")
                continue
            sources = _list_pulse_sources()
            src_name = _select_pulse_source(device, sources)
            cmd = [
                "parec",
                "--raw",
                f"--rate={rate}",
                f"--channels={ch}",
                "--format=s16le",
                "--latency-msec=10",
            ]
            if src_name:
                cmd.append(f"--device={src_name}")
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
            )
            label = src_name or "default PulseAudio mic"
            return CaptureStream("pulse", label, rate, ch, proc=proc)

        if cand == "sox":
            sox_bin = shutil.which("rec") or shutil.which("sox")
            if not sox_bin:
                errors.append("sox: rec/sox not installed")
                continue
            if os.path.basename(sox_bin) == "rec":
                cmd = [sox_bin, "-q", "-t", "raw", "-r", str(rate), "-c", str(ch), "-e", "signed-integer", "-b", "16", "-L", "-"]
            else:
                cmd = [sox_bin, "-q", "-d", "-t", "raw", "-r", str(rate), "-c", str(ch), "-e", "signed-integer", "-b", "16", "-L", "-"]
            env = dict(os.environ)
            if device:
                env["AUDIODEV"] = device
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                env=env,
            )
            return CaptureStream("sox", device or os.path.basename(sox_bin), rate, ch, proc=proc)

        if cand == "ffmpeg":
            ff_bin = shutil.which("ffmpeg")
            if not ff_bin:
                errors.append("ffmpeg: ffmpeg not installed")
                continue
            pulse_ok, _ = _ensure_pulse_daemon(auto_start=True)
            if pulse_ok:
                in_fmt = "pulse"
                in_dev = device or "default"
            elif not is_termux_env():
                in_fmt = "alsa"
                in_dev = device or "default"
            else:
                errors.append("ffmpeg: PulseAudio daemon unavailable on Termux")
                continue
            cmd = [
                ff_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                in_fmt,
                "-i",
                in_dev,
                "-ac",
                str(ch),
                "-ar",
                str(rate),
                "-f",
                "s16le",
                "-acodec",
                "pcm_s16le",
                "pipe:1",
            ]
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
            return CaptureStream("ffmpeg", f"{in_fmt}:{in_dev}", rate, ch, proc=proc)

        if cand == "sounddevice":
            sd_ok, sd_msg, sd_devs = _probe_sounddevice_inputs()
            if not sd_ok:
                errors.append(f"sounddevice: {sd_msg}")
                continue
            import sounddevice as sd

            dev_arg = None
            dev_label = "PortAudio default"
            if device:
                try:
                    dev_arg = int(device)
                except ValueError:
                    dev_arg = device
                dev_label = str(device)
            elif sd_devs:
                def_dev = next((d for d in sd_devs if d.is_default), sd_devs[0])
                dev_label = def_dev.name

            q: queue.Queue = queue.Queue(maxsize=64)
            blk = frame_samples(rate)

            def _cb(indata, frames, time_info, status):  # noqa: ARG001
                try:
                    q.put_nowait(bytes(indata))
                except queue.Full:
                    pass

            stream = sd.RawInputStream(
                samplerate=rate,
                channels=ch,
                dtype="int16",
                blocksize=blk,
                device=dev_arg,
                callback=_cb,
            )
            stream.start()
            return CaptureStream("sounddevice", dev_label, rate, ch, sd_stream=stream, sd_queue=q)

    report = inspect_environment(auto_start_pulse=False, include_termux_telemetry=False)
    detail = "; ".join(errors) if errors else "no capture backend available"
    raise RuntimeError(f"Could not open audio input ({detail}).\n\n{format_backend_advice(report)}")
