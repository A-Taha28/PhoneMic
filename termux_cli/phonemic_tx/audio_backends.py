"""Ranked Termux/Linux audio capture backends, Termux:API streaming, mic permission assistant, and WakeLock."""

from __future__ import annotations

import array
import atexit
import json
import math
import os
import queue
import re
import select
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field

from .protocol import frame_samples

BACKEND_ORDER = ("pulse", "sox", "ffmpeg", "termux-api", "sounddevice")

DEPENDENCY_CATALOG = (
    {
        "pkg": "pulseaudio",
        "binaries": ("parec", "pactl", "pulseaudio"),
        "role": "Recommended (if Termux has mic perm)",
        "why": "Lowest-latency 10 ms real-time mic capture via OpenSL ES (module-sles-source).",
    },
    {
        "pkg": "sox",
        "binaries": ("rec", "sox"),
        "role": "Fallback",
        "why": "Lightweight raw PCM microphone pipe if PulseAudio is unavailable.",
    },
    {
        "pkg": "ffmpeg",
        "binaries": ("ffmpeg",),
        "role": "Recommended / Decoder",
        "why": "Direct ALSA/Pulse capture and required decoder for the Termux:API mic bridge.",
    },
    {
        "pkg": "termux-api",
        "binaries": ("termux-microphone-record", "termux-wake-lock", "termux-audio-info"),
        "role": "Termux:API Bridge + WakeLock",
        "why": "Streams mic via Termux:API (16 kHz mono AMR-WB) when Termux APK lacks RECORD_AUDIO, plus wake-lock & telemetry.",
    },
)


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


@dataclass(frozen=True)
class MicProbeResult:
    ok: bool
    backend: str
    source: str
    frames_read: int
    peak_db: float
    all_zero: bool
    permission_suspected: bool
    error: str = ""
    detail: str = ""


@dataclass(frozen=True)
class TermuxApiBridgeStatus:
    cli_installed: bool
    app_reachable: bool
    mic_usable: bool
    reason: str
    fix: str = ""


def is_termux_env() -> bool:
    prefix = os.environ.get("PREFIX", "")
    return bool(
        os.environ.get("TERMUX_VERSION")
        or "com.termux" in prefix
        or os.path.isdir("/data/data/com.termux/files/usr")
    )


def _android_clean_env() -> dict[str, str]:
    """Strip Termux LD_PRELOAD / LD_LIBRARY_PATH when invoking Android /system/bin tools like `am`."""
    env = dict(os.environ)
    env.pop("LD_PRELOAD", None)
    if is_termux_env():
        env.pop("LD_LIBRARY_PATH", None)
    return env


def _run_quick(cmd: list[str], timeout: float = 2.5, clean_android_env: bool = False) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=(_android_clean_env() if clean_android_env else None),
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", f"Timed out after {timeout:.1f}s"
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


def _parse_pulse_sample_spec(spec: str) -> tuple[int, int]:
    """Extract (channels, sample_rate) from a PulseAudio sample_spec string."""
    rate = 48000
    ch = 1
    if spec:
        m_rate = re.search(r"(\d+)\s*Hz", spec, re.IGNORECASE)
        if m_rate:
            try:
                parsed_r = int(m_rate.group(1))
                if 8000 <= parsed_r <= 192000:
                    rate = parsed_r
            except ValueError:
                pass
        m_ch = re.search(r"(\d+)\s*ch", spec, re.IGNORECASE)
        if m_ch:
            try:
                parsed_c = int(m_ch.group(1))
                ch = 2 if parsed_c >= 2 else 1
            except ValueError:
                pass
    return ch, rate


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
        hw_ch, hw_rate = _parse_pulse_sample_spec(spec)
        is_mon = name.endswith(".monitor")
        note = "output monitor (loopback)" if is_mon else "microphone source"
        if spec:
            note = f"{note} ({spec})"
        dev = CaptureDevice(
            backend="pulse",
            device_id=name,
            name=name,
            channels=hw_ch,
            default_rate=hw_rate,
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


def _parse_termux_api_output(out: str, err: str) -> str:
    combined = (out or "").strip() or (err or "").strip()
    if not combined:
        return ""
    try:
        parsed = json.loads(combined)
        if isinstance(parsed, dict) and parsed.get("error"):
            return str(parsed["error"])
    except Exception:
        pass
    return combined.splitlines()[0].strip()


def probe_termux_api_ipc(timeout: float = 3.0) -> tuple[bool, str]:
    """Check whether Termux CLI can actually talk to the Termux:API Android companion app."""
    if not shutil.which("termux-microphone-record"):
        return False, "`termux-api` package not installed in Termux (`pkg install termux-api`)"
    rc, out, err = _run_quick(["termux-microphone-record", "-i"], timeout=timeout)
    if rc == 124:
        return (
            False,
            "Timed out talking to Termux:API app (missing Termux:API APK, battery killed, or Play Store vs F-Droid mismatch)",
        )
    msg = _parse_termux_api_output(out, err)
    if rc != 0:
        return False, msg or f"termux-microphone-record -i failed (exit {rc})"
    if msg and ("error" in msg.lower() or "denied" in msg.lower() or "permission" in msg.lower()):
        return False, msg
    return True, "Termux:API IPC connected"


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
            "termux-open",
            "termux-open-url",
            "am",
            "pkg",
            "su",
        )
    }

    backends: list[BackendStatus] = []

    if bins["parec"]:
        pulse_ok, pulse_msg = _ensure_pulse_daemon(auto_start=auto_start_pulse)
        sources = _list_pulse_sources() if pulse_ok else []
        mic_sources = [d for d in sources if not d.device_id.endswith(".monitor")]
        if pulse_ok and not mic_sources and termux and auto_start_pulse and bins["pactl"]:
            _run_quick(["pactl", "load-module", "module-sles-source"], timeout=2.0)
            sources = _list_pulse_sources()
            mic_sources = [d for d in sources if not d.device_id.endswith(".monitor")]

        if pulse_ok and mic_sources:
            reason = f"Ready ({len(mic_sources)} mic source(s))"
            ready = True
        elif pulse_ok and not termux:
            reason = "PulseAudio running (default source)"
            ready = True
        elif pulse_ok:
            # On Termux, only `.monitor` exists when Android blocks `module-sles-source` (missing RECORD_AUDIO)
            reason = "No Android mic source (module-sles-source blocked — com.termux lacks RECORD_AUDIO)"
            ready = False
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

    sox_bin = "rec" if bins["rec"] else ("sox" if bins["sox"] else "")
    if sox_bin:
        sox_ready = (not termux) or backends[0].ready
        sox_reason = (
            f"Ready via `{sox_bin}` raw pipe"
            if sox_ready
            else f"`{sox_bin}` installed, but Termux has no OpenSL ES / PulseAudio mic source"
        )
        backends.append(
            BackendStatus(
                name="sox",
                label=f"SoX ({sox_bin})",
                available=True,
                ready=sox_ready,
                reason=sox_reason,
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

    if bins["ffmpeg"]:
        pulse_ready = backends[0].ready
        ff_src = "pulse" if (termux or pulse_ready or bins["parec"]) else "alsa"
        ff_ready = pulse_ready or not termux
        backends.append(
            BackendStatus(
                name="ffmpeg",
                label="FFmpeg",
                available=True,
                ready=ff_ready,
                reason=(
                    f"Ready via `{ff_src}` input"
                    if ff_ready
                    else "ffmpeg found, waiting for PulseAudio mic source (or use `termux-api` backend)"
                ),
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

    if bins["termux-microphone-record"] and bins["ffmpeg"]:
        backends.append(
            BackendStatus(
                name="termux-api",
                label="Termux:API Bridge",
                available=True,
                ready=True,
                reason="Ready via `termux-microphone-record` + `ffmpeg` (16 kHz mono AMR-WB upsampled to target stream rate)",
                devices=(CaptureDevice("termux-api", "amr_wb", "Termux:API Microphone (AMR-WB 16 kHz mono)", channels=1, default_rate=16000, is_default=True),),
                install_hint="pkg install termux-api ffmpeg  (plus Termux:API Android app)",
            )
        )
    else:
        missing_parts = []
        if not bins["termux-microphone-record"]:
            missing_parts.append("termux-api")
        if not bins["ffmpeg"]:
            missing_parts.append("ffmpeg")
        backends.append(
            BackendStatus(
                name="termux-api",
                label="Termux:API Bridge",
                available=False,
                ready=False,
                reason=f"Needs {' + '.join(missing_parts)} installed",
                install_hint="pkg install termux-api ffmpeg  (plus Termux:API Android app)",
            )
        )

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
    if bins["termux-microphone-record"] and not bins["ffmpeg"]:
        notes.append("Install `ffmpeg` (`pkg install ffmpeg`) so PhoneMic can stream live audio through Termux:API!")
    if termux and preferred is None:
        notes.append("Run `phonemic permission` to diagnose Android mic permissions or install backends.")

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
        "What you need:",
        "  1. PulseAudio (Best 10 ms latency — if your Termux APK has mic permission):",
        "       pkg update && pkg install pulseaudio",
        '       pulseaudio --start --load="module-sles-source" --exit-idle-time=-1',
        "  2. Termux:API + FFmpeg (Works even when standard Termux APK hides Mic permission!):",
        "       - Install the Termux:API Android app from the SAME source as Termux (both F-Droid or both GitHub)",
        "       - Grant Microphone permission in Android Settings -> Apps -> Termux:API -> Permissions -> Microphone",
        "       - Run: pkg install termux-api ffmpeg",
        "  3. SoX / FFmpeg fallback pipes:",
        "       pkg install sox pulseaudio",
        "  4. Python sounddevice (PortAudio):",
        "       pkg install portaudio && pip install sounddevice",
    ]
    if rep.has_termux_api_mic and not rep.binaries.get("ffmpeg", False):
        lines.extend([
            "",
            "Tip: `termux-microphone-record` (Termux:API) is already installed!",
            "Run `pkg install ffmpeg` so PhoneMic can use the `termux-api` live stream bridge.",
        ])
    if rep.is_termux:
        lines.extend([
            "",
            "Run `phonemic permission` to check why Android is blocking microphone access.",
        ])
    return "\n".join(lines)


def _dependency_status_rows(report: EnvironmentReport) -> list[dict]:
    rows = []
    for item in DEPENDENCY_CATALOG:
        installed = any(report.binaries.get(b, False) for b in item["binaries"])
        rows.append(
            {
                "pkg": item["pkg"],
                "role": item["role"],
                "why": item["why"],
                "installed": installed,
            }
        )
    return rows


def run_first_run_setup(
    report: EnvironmentReport | None = None,
    interactive: bool = True,
    input_fn=input,
    print_fn=print,
    runner=subprocess.run,
) -> EnvironmentReport:
    """Explain required/optional dependencies on first start and ask whether to install missing ones."""
    rep = report or inspect_environment(auto_start_pulse=False, include_termux_telemetry=False)
    rows = _dependency_status_rows(rep)
    missing = [r for r in rows if not r["installed"]]

    print_fn("\033[1;36mPhoneMic Termux CLI — First-Time Dependency & Audio Check\033[0m")
    print_fn("\033[90m" + ("─" * 62) + "\033[0m")
    print_fn("PhoneMic streams live PCM audio with Python stdlib (no heavy pip packages).")
    print_fn("Here is what each Termux package provides:")
    print_fn("")
    for r in rows:
        badge = "\033[32m[INSTALLED]\033[0m" if r["installed"] else "\033[33m[MISSING  ]\033[0m"
        print_fn(f"  {badge} \033[1m{r['pkg']:<11}\033[0m ({r['role']}) - {r['why']}")
    print_fn("")

    if not missing:
        print_fn("\033[32mAll recommended packages are already installed.\033[0m")
        return inspect_environment(auto_start_pulse=True, include_termux_telemetry=False)

    if not interactive:
        print_fn("Non-interactive session: skipping package installation prompt.")
        return rep

    if not shutil.which("pkg"):
        print_fn("`pkg` package manager was not detected here; install missing audio tools with your system package manager.")
        return rep

    print_fn("Would you like to install missing dependencies now?")
    print_fn("  [1] Recommended capture setup  (pulseaudio + sox)")
    print_fn("  [2] Full Termux + API bridge   (pulseaudio + sox + ffmpeg + termux-api)")
    print_fn("  [3] Custom choice              (pick packages)")
    print_fn("  [N] No, skip installation      (continue without installing)")
    try:
        choice = input_fn("Select [1/2/3/N]: ").strip().lower()
    except EOFError:
        choice = "n"

    to_install: list[str] = []
    if choice in ("1", "y", "yes"):
        to_install = [p for p in ("pulseaudio", "sox") if not any(r["pkg"] == p and r["installed"] for r in rows)]
    elif choice == "2":
        to_install = [p for p in ("pulseaudio", "sox", "ffmpeg", "termux-api") if not any(r["pkg"] == p and r["installed"] for r in rows)]
    elif choice == "3":
        for r in missing:
            try:
                ans = input_fn(f"  Install {r['pkg']} ({r['role']})? [y/N]: ").strip().lower()
            except EOFError:
                ans = "n"
            if ans in ("y", "yes"):
                to_install.append(r["pkg"])
    else:
        print_fn("Skipped dependency installation. You can run `phonemic setup` or `phonemic check` anytime.")
        return rep

    if not to_install:
        print_fn("Nothing new selected to install.")
        return rep

    print_fn(f"\033[36mInstalling: {', '.join(to_install)}...\033[0m")
    try:
        runner(["pkg", "update", "-y"], check=False)
        res = runner(["pkg", "install", "-y", *to_install], check=False)
        if getattr(res, "returncode", 1) == 0:
            print_fn("\033[32mPackages installed successfully.\033[0m")
        else:
            print_fn("\033[33m`pkg install` finished with warnings; verify output above.\033[0m")
    except Exception as exc:  # noqa: BLE001
        print_fn(f"\033[31mFailed to run pkg install: {exc}\033[0m")

    return inspect_environment(auto_start_pulse=True, include_termux_telemetry=False)


def _check_termux_manifest_mic_declared() -> tuple[bool | None, str]:
    """Best-effort check whether com.termux declares RECORD_AUDIO on this Android build."""
    if not shutil.which("dumpsys"):
        return None, "dumpsys unavailable"
    rc, out, err = _run_quick(["dumpsys", "package", "com.termux"], timeout=2.5, clean_android_env=True)
    if rc != 0 or not out:
        return None, (err or "cannot query package manager from non-shell UID").strip()
    has_decl = "android.permission.RECORD_AUDIO" in out
    if has_decl:
        if "android.permission.RECORD_AUDIO: granted=true" in out:
            return True, "RECORD_AUDIO declared and granted to com.termux"
        return True, "RECORD_AUDIO declared on com.termux (not yet granted)"
    return False, "com.termux APK manifest does not declare RECORD_AUDIO"


def _check_android_pkg_visible(package_name: str) -> bool | None:
    if not shutil.which("pm"):
        return None
    rc, out, _ = _run_quick(["pm", "path", package_name], timeout=2.0, clean_android_env=True)
    if rc == 0 and "package:" in out:
        return True
    return None


def probe_mic_capture(backend: str = "auto", device: str = "", duration_sec: float = 0.30) -> MicProbeResult:
    """Open live capture briefly and verify frames arrive and are not all zeros."""
    cap = None
    try:
        cap = open_capture_stream(backend=backend, rate=48000, channels=1, device=device)
        target_frames = max(3, int(round(duration_sec / 0.01)))
        frames = 0
        max_abs = 0
        for i in range(target_frames):
            frame_timeout = max(1.5, float(getattr(cap, "startup_timeout", 1.5))) if i == 0 else 1.5
            raw = cap.read_frame(timeout=frame_timeout)
            if not raw:
                break
            frames += 1
            arr = array.array("h")
            arr.frombytes(raw)
            if sys.byteorder == "big":
                arr.byteswap()
            for s in arr:
                a = -s if s < 0 else s
                if a > max_abs:
                    max_abs = a
        if frames == 0:
            err_tail = cap.stderr_tail()
            perm_suspect = any(tok in err_tail.lower() for tok in ("permission", "denied", "not allowed", "open", "audio", "termux:api"))
            return MicProbeResult(
                ok=False,
                backend=cap.backend_name,
                source=cap.source_label,
                frames_read=0,
                peak_db=-60.0,
                all_zero=True,
                permission_suspected=True if (perm_suspect or is_termux_env()) else False,
                error=err_tail or "No audio frames received from capture backend",
                detail="Capture stream closed immediately without audio data.",
            )
        level = min(1.0, max_abs / 32768.0)
        peak_db = max(-60.0, 20.0 * math.log10(level)) if level > 1e-4 else -60.0
        all_zero = max_abs == 0
        return MicProbeResult(
            ok=not all_zero,
            backend=cap.backend_name,
            source=cap.source_label,
            frames_read=frames,
            peak_db=peak_db,
            all_zero=all_zero,
            permission_suspected=all_zero and is_termux_env(),
            detail=("All samples were zero (mic muted or Android permission blocked)" if all_zero else f"Captured {frames} frames cleanly"),
        )
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
        return MicProbeResult(
            ok=False,
            backend=backend,
            source=device or "-",
            frames_read=0,
            peak_db=-60.0,
            all_zero=True,
            permission_suspected=is_termux_env(),
            error=msg.splitlines()[0],
            detail=msg,
        )
    finally:
        if cap is not None:
            cap.close()


def _sweep_stale_termux_api_temps(dirs: list[str] | tuple[str, ...], max_age_sec: float = 60.0) -> None:
    """Remove stale orphaned phonemic_mic_*.amr / phonemic_perm_*.amr files from crashed sessions."""
    now = time.time()
    for base in dirs:
        if not base or not os.path.isdir(base):
            continue
        try:
            for name in os.listdir(base):
                if (name.startswith("phonemic_mic_") or name.startswith("phonemic_perm_")) and name.endswith(".amr"):
                    path = os.path.join(base, name)
                    try:
                        st = os.stat(path)
                        if (now - st.st_mtime) >= max_age_sec:
                            os.unlink(path)
                    except OSError:
                        pass
        except OSError:
            pass


def _pick_termux_api_temp_path(suffix: str = ".amr") -> str:
    """Pick a writable path reachable by both Termux and Termux:API."""
    candidates = [tempfile.gettempdir()]
    if os.path.isdir("/sdcard") and os.access("/sdcard", os.W_OK):
        candidates.append("/sdcard")
    _sweep_stale_termux_api_temps(candidates)
    base = candidates[0]
    fd, path = tempfile.mkstemp(prefix="phonemic_mic_", suffix=suffix, dir=base)
    os.close(fd)
    try:
        os.unlink(path)
    except OSError:
        pass
    return path


def _prompt_termux_api_mic_permission(print_fn=print) -> tuple[bool, str]:
    """Test Termux:API IPC and trigger/verify microphone recording via `termux-microphone-record`."""
    if not shutil.which("termux-microphone-record"):
        return False, "`termux-microphone-record` (`pkg install termux-api`) is not installed."

    ipc_ok, ipc_msg = probe_termux_api_ipc(timeout=3.5)
    if not ipc_ok:
        return False, ipc_msg

    # Try $TMPDIR first; if Termux & Termux:API don't share UID and /sdcard is writable, retry /sdcard
    dirs_to_try = [tempfile.gettempdir()]
    if os.path.isdir("/sdcard") and os.access("/sdcard", os.W_OK):
        dirs_to_try.append("/sdcard")

    print_fn("Testing Termux:API recording — tap 'Allow' if Android shows a Microphone prompt...")
    last_err = ""
    for d in dirs_to_try:
        fd, tmp_file = tempfile.mkstemp(prefix="phonemic_perm_", suffix=".amr", dir=d)
        os.close(fd)
        try:
            try:
                os.unlink(tmp_file)
            except OSError:
                pass
            rc, out, err = _run_quick(["termux-microphone-record", "-e", "amr_wb", "-l", "2", "-f", tmp_file], timeout=6.0)
            msg = _parse_termux_api_output(out, err)
            if rc == 124:
                return False, "Termux:API timed out (companion app missing, different APK signature than Termux, or battery-killed)."
            if msg and any(tok in msg.lower() for tok in ("permission", "denied", "error", "grant")):
                _run_quick(["termux-microphone-record", "-q"], timeout=2.0)
                return False, f"Termux:API denied/error: {msg}"
            # Give MediaRecorder up to 1.4s to write AMR-WB frames
            for _ in range(14):
                time.sleep(0.1)
                if os.path.exists(tmp_file) and os.path.getsize(tmp_file) > 16:
                    _run_quick(["termux-microphone-record", "-q"], timeout=2.0)
                    return True, f"Termux:API microphone access works! (wrote {os.path.getsize(tmp_file)} bytes)"
            _run_quick(["termux-microphone-record", "-q"], timeout=2.0)
            last_err = msg or f"Recording file stayed empty in {d} (exit {rc})"
        finally:
            try:
                if os.path.exists(tmp_file):
                    os.unlink(tmp_file)
            except OSError:
                pass

    return (
        False,
        f"{last_err}. On Android 12+, background terminals cannot trigger popups: open Android Settings -> "
        "Apps -> Termux:API -> Permissions -> Microphone -> Allow (and tap 3-dot -> 'Allow restricted settings' if greyed out).",
    )


def _open_android_app_permissions(package_name: str) -> tuple[bool, str]:
    """Open Android App Info settings cleanly from Termux without LD_PRELOAD crashes."""
    am_bins = [p for p in ("/system/bin/am", shutil.which("am") or "") if p and os.path.exists(p)]
    if not am_bins and shutil.which("am"):
        am_bins = ["am"]

    last_err = ""
    for am_bin in am_bins:
        for extra in (["--user", "0"], []):
            cmd = [am_bin, "start", *extra, "-a", "android.settings.APPLICATION_DETAILS_SETTINGS", "-d", f"package:{package_name}"]
            rc, out, err = _run_quick(cmd, timeout=4.0, clean_android_env=True)
            if rc == 0 and "error:" not in (out + err).lower():
                return True, f"Opened Android App Settings for `{package_name}`. Go to Permissions -> Microphone -> Allow."
            last_err = (err or out or f"exit {rc}").strip()

    return False, last_err or "`am` could not open Android Settings (open Settings -> Apps manually)."


def _try_root_grant_mic(package_name: str = "com.termux") -> tuple[bool, str]:
    if not shutil.which("su"):
        return False, "`su` (root) is not available."
    rc1, out1, err1 = _run_quick(["su", "-c", f"pm grant {package_name} android.permission.RECORD_AUDIO"], timeout=4.0, clean_android_env=True)
    rc2, out2, err2 = _run_quick(["su", "-c", f"appops set {package_name} RECORD_AUDIO allow"], timeout=4.0, clean_android_env=True)
    if rc1 == 0 or rc2 == 0:
        return True, f"Root permission/appops applied for {package_name}."
    return False, (err1 or out1 or err2 or out2 or "Root grant failed (package may not declare RECORD_AUDIO)").strip()


def run_mic_permission_assistant(
    interactive: bool = True,
    backend: str = "auto",
    input_fn=input,
    print_fn=print,
    color: bool | None = None,
) -> bool:
    """Diagnose why Android blocks Termux mic access and guide all real recovery paths."""
    use_color = (
        bool(sys.stdout is not None and sys.stdout.isatty() and not os.environ.get("NO_COLOR"))
        if color is None
        else bool(color)
    )

    def _c(code: str, txt: str) -> str:
        return f"\033[{code}m{txt}\033[0m" if use_color else txt

    rep = inspect_environment(auto_start_pulse=True, include_termux_telemetry=False)
    print_fn(_c("1;36", "PhoneMic Microphone Permission & Audio Troubleshooter"))
    print_fn(_c("90", "─" * 62))

    if rep.preferred_backend is not None:
        probe = probe_mic_capture(backend=backend)
        if probe.ok:
            print_fn(f"{_c('32', '[ OK ]')} Live capture works via {probe.backend} ({probe.source}), peak {probe.peak_db:.1f} dBFS.")
            return True
        raw_err = (probe.error or probe.detail or "capture failed").strip()
        short_err = raw_err.splitlines()[-1].strip() if raw_err else "capture failed"
        print_fn(f"{_c('33', '[WARN]')} Capture probe ({probe.backend}) failed: {short_err}")
    else:
        print_fn(f"{_c('33', '[WARN]')} No working live audio capture backend is ready.")

    declared, decl_msg = _check_termux_manifest_mic_declared()
    pulse_st = next((b for b in rep.backends if b.name == "pulse"), None)
    if declared is False or (pulse_st and pulse_st.available and not pulse_st.ready):
        print_fn("\033[33m[FACT]\033[0m Standard Termux APKs (F-Droid / GitHub) do NOT include RECORD_AUDIO in their")
        print_fn("       manifest. That is why Android Settings hides Microphone for Termux and why")
        print_fn("       PulseAudio/SoX inside Termux cannot open the mic directly.")
    elif declared is True:
        print_fn(f"\033[36m[INFO]\033[0m {decl_msg}.")

    # Diagnose Termux:API right away so user sees the exact blocker
    if rep.has_termux_api_mic:
        ipc_ok, ipc_msg = probe_termux_api_ipc(timeout=3.0)
        badge = "\033[32m[ OK ]\033[0m" if ipc_ok else "\033[31m[FAIL]\033[0m"
        print_fn(f"{badge} Termux:API IPC: {ipc_msg}")
        if not ipc_ok:
            print_fn("       Fix checklist:")
            print_fn("       1. Both 'Termux' AND 'Termux:API' Android APKs must be installed from the SAME source")
            print_fn("          (both F-Droid, or both GitHub — mixing Play Store + F-Droid breaks IPC!).")
            print_fn("       2. Open the Termux:API app info -> Battery -> set to 'Unrestricted'.")
        elif not rep.binaries.get("ffmpeg", False):
            print_fn("\033[33m[NEED]\033[0m Install `ffmpeg` (`pkg install ffmpeg`) so PhoneMic can stream audio via Termux:API!")
    else:
        api_apk_seen = _check_android_pkg_visible("com.termux.api")
        if api_apk_seen:
            print_fn("\033[33m[NEED]\033[0m Termux:API Android app is installed, but Termux package `termux-api` is missing!")
            print_fn("       Run: pkg install termux-api ffmpeg")
        else:
            print_fn("\033[33m[INFO]\033[0m Termux:API CLI (`pkg install termux-api`) is not installed.")

    if not interactive:
        print_fn("\nHow to fix microphone access:")
        print_fn("  1. Best Termux path (works even when Termux APK hides Mic permission):")
        print_fn("       a) Install Termux + Termux:API from the SAME source (both F-Droid or both GitHub)")
        print_fn("       b) Run in Termux: pkg install termux-api ffmpeg")
        print_fn("       c) Android Settings -> Apps -> Termux:API -> Permissions -> Microphone -> Allow")
        print_fn("          (Android 13+: tap 3-dot top-right in App Info -> 'Allow restricted settings' first)")
        print_fn("  2. ADB (only if your Termux APK itself declares RECORD_AUDIO):")
        print_fn("       adb shell cmd appops set com.termux RECORD_AUDIO allow")
        print_fn("  3. Alternative: install the native PhoneMic Android APK (includes built-in RECORD_AUDIO).")
        return False

    while True:
        print_fn("\nActions:")
        if rep.has_termux_api_mic:
            print_fn("  [1] Test Termux:API microphone recording (`termux-microphone-record`)")
            print_fn("  [2] Open Android Settings for Termux:API (grant Microphone + Unrestricted Battery)")
        else:
            print_fn("  [1] Install `termux-api` + `ffmpeg` now (`pkg install`)")
            print_fn("  [2] Open Android Settings for Termux:API (if companion APK is installed)")
        print_fn("  [3] Open Android Settings for Termux (`com.termux`)")
        if rep.binaries.get("su"):
            print_fn("  [4] Root grant (`su pm grant` + `appops set` for com.termux & com.termux.api)")
        else:
            print_fn("  [4] Show ADB commands & why standard Termux hides Microphone permission")
        print_fn("  [5] Re-test live microphone capture (`phonemic` stream probe)")
        print_fn("  [Q] Back / Done")

        try:
            ans = input_fn("Select option: ").strip().lower()
        except EOFError:
            return False

        if ans in ("q", "quit", "exit", ""):
            return False
        if ans == "1":
            if rep.has_termux_api_mic:
                ok, msg = _prompt_termux_api_mic_permission(print_fn=print_fn)
                print_fn(("\033[32m" if ok else "\033[33m") + msg + "\033[0m")
                if ok and not rep.binaries.get("ffmpeg", False):
                    print_fn("Next: run `pkg install ffmpeg` (or pick [1] after restarting) to enable `termux-api` streaming.")
            else:
                if shutil.which("pkg"):
                    print_fn("Installing `termux-api` and `ffmpeg`...")
                    subprocess.run(["pkg", "install", "-y", "termux-api", "ffmpeg"], check=False)
                    rep = inspect_environment(auto_start_pulse=True, include_termux_telemetry=False)
                else:
                    print_fn("`pkg` not available. Run: pkg install termux-api ffmpeg")
        elif ans == "2":
            ok, msg = _open_android_app_permissions("com.termux.api")
            print_fn(msg)
            if not ok:
                print_fn("Open Android Settings -> Apps -> Termux:API -> Permissions -> Microphone -> Allow.")
            print_fn("Android 13+ tip: if Permissions are greyed out, tap the 3-dot menu (⋮) -> 'Allow restricted settings'.")
        elif ans == "3":
            ok, msg = _open_android_app_permissions("com.termux")
            print_fn(msg)
            print_fn("Note: if 'Microphone' is missing inside Termux -> Permissions, your Termux APK omitted")
            print_fn("RECORD_AUDIO at build time. Use Termux:API (options [1]+[2]) or the native PhoneMic APK instead.")
        elif ans == "4":
            if rep.binaries.get("su"):
                ok1, msg1 = _try_root_grant_mic("com.termux")
                ok2, msg2 = _try_root_grant_mic("com.termux.api")
                print_fn(f"com.termux    : {msg1}")
                print_fn(f"com.termux.api: {msg2}")
                if not ok1 and not ok2:
                    print_fn("Note: even root cannot grant RECORD_AUDIO if the APK manifest omits it.")
            else:
                print_fn("\nADB commands from your PC (if your Termux APK declares RECORD_AUDIO):")
                print_fn("  adb shell pm grant com.termux android.permission.RECORD_AUDIO")
                print_fn("  adb shell cmd appops set com.termux RECORD_AUDIO allow")
                print_fn("  adb shell pm grant com.termux.api android.permission.RECORD_AUDIO")
                print_fn("  adb shell cmd appops set com.termux.api RECORD_AUDIO allow")
                print_fn("\nIf both Termux and Termux:API still cannot access mic:")
                print_fn("  - Ensure Termux & Termux:API came from the SAME store (both F-Droid or both GitHub).")
                print_fn("  - Or install the native PhoneMic Android APK (`PhoneMic.apk`), which has RECORD_AUDIO built in.")
        elif ans == "5":
            rep = inspect_environment(auto_start_pulse=True, include_termux_telemetry=False)
            probe = probe_mic_capture(backend=backend)
            if probe.ok:
                print_fn(f"\033[32m[PASS]\033[0m Mic capture succeeded! ({probe.backend}, peak {probe.peak_db:.1f} dBFS)")
                return True
            print_fn(f"\033[31m[FAIL]\033[0m {probe.error or probe.detail}")
        else:
            print_fn("Invalid choice.")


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
        hw_rate: int | None = None,
        hw_channels: int | None = None,
        proc: subprocess.Popen | None = None,
        sd_stream=None,
        sd_queue: queue.Queue | None = None,
        on_close=None,
        error_fn=None,
        startup_timeout: float = 1.5,
    ):
        self.backend_name = backend_name
        self.source_label = source_label
        self.rate = int(rate)
        self.channels = 2 if int(channels) == 2 else 1
        self.hw_rate = int(hw_rate) if hw_rate is not None else self.rate
        self.hw_channels = (2 if int(hw_channels) == 2 else 1) if hw_channels is not None else self.channels
        self.startup_timeout = max(1.5, float(startup_timeout))
        self.frame_bytes = frame_samples(self.rate) * self.channels * 2
        self._proc = proc
        self._sd_stream = sd_stream
        self._sd_queue = sd_queue
        self._on_close = on_close
        self._error_fn = error_fn
        self._buf = bytearray()
        self._closed = False
        self.eof = False

    def read_frame(self, timeout: float = 1.5) -> bytes:
        if self._closed or self.eof:
            return b""
        if self._sd_queue is not None:
            while len(self._buf) < self.frame_bytes and not self._closed:
                try:
                    chunk = self._sd_queue.get(timeout=timeout)
                except queue.Empty:
                    return b""
                if chunk is None:
                    self.eof = True
                    return b""
                self._buf.extend(chunk)
            if len(self._buf) < self.frame_bytes:
                return b""
            out = bytes(self._buf[: self.frame_bytes])
            del self._buf[: self.frame_bytes]
            return out

        assert self._proc is not None and self._proc.stdout is not None
        stdout = self._proc.stdout
        fd = stdout.fileno()
        deadline = time.monotonic() + max(0.05, float(timeout))
        while len(self._buf) < self.frame_bytes and not self._closed:
            rem = deadline - time.monotonic()
            if rem <= 0:
                if self._proc.poll() is not None:
                    self.eof = True
                return b""
            r, _, _ = select.select([fd], [], [], rem)
            if not r:
                if self._proc.poll() is not None:
                    self.eof = True
                return b""
            need = self.frame_bytes - len(self._buf)
            chunk = os.read(fd, need)
            if not chunk:
                self.eof = True
                return b""
            self._buf.extend(chunk)
        out = bytes(self._buf[: self.frame_bytes])
        del self._buf[: self.frame_bytes]
        return out

    def stderr_tail(self) -> str:
        parts = []
        if self._error_fn is not None:
            try:
                custom = self._error_fn()
                if custom:
                    parts.append(str(custom))
            except Exception:
                pass
        if self._proc is not None and self._proc.stderr is not None:
            err_stream = self._proc.stderr
            try:
                fd = err_stream.fileno()
                chunks: list[bytes] = []
                # Never block waiting for EOF on stderr if the subprocess is still running
                for _ in range(16):
                    r, _, _ = select.select([fd], [], [], 0.02)
                    if not r:
                        break
                    chunk = os.read(fd, 4096)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    if sum(len(c) for c in chunks) >= 16384:
                        break
                txt = b"".join(chunks).decode("utf-8", errors="ignore").strip()
                if txt:
                    parts.append(txt)
            except Exception:
                # Fallback for fake/mock streams without a real OS file descriptor:
                # only read synchronously if the process has already exited.
                try:
                    if self._proc.poll() is not None:
                        data = err_stream.read()
                        txt = data.decode("utf-8", errors="ignore").strip() if isinstance(data, bytes) else str(data).strip()
                        if txt:
                            parts.append(txt)
                except Exception:
                    pass
        return " | ".join(parts)

    def close(self):
        self._closed = True
        if self._on_close is not None:
            try:
                self._on_close()
            except Exception:
                pass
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
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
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


_WORKING_TERMUX_API_DIR: str | None = None


def _pick_termux_api_temp_candidates(suffix: str = ".amr") -> list[str]:
    """Build ordered writable temp paths reachable by Termux and Termux:API."""
    dirs: list[str] = []
    if _WORKING_TERMUX_API_DIR and os.path.isdir(_WORKING_TERMUX_API_DIR) and os.access(_WORKING_TERMUX_API_DIR, os.W_OK):
        dirs.append(_WORKING_TERMUX_API_DIR)
    tmp_dir = tempfile.gettempdir()
    if tmp_dir not in dirs:
        dirs.append(tmp_dir)
    if os.path.isdir("/sdcard") and os.access("/sdcard", os.W_OK) and "/sdcard" not in dirs:
        dirs.append("/sdcard")
    _sweep_stale_termux_api_temps(dirs)
    paths: list[str] = []
    for base in dirs:
        try:
            fd, p = tempfile.mkstemp(prefix="phonemic_mic_", suffix=suffix, dir=base)
            os.close(fd)
            try:
                os.unlink(p)
            except OSError:
                pass
            paths.append(p)
        except OSError:
            pass
    return paths or [_pick_termux_api_temp_path(suffix=suffix)]


def _open_termux_api_stream(rate: int, channels: int) -> CaptureStream:
    """Live stream Termux:API AMR-WB (16 kHz mono) mic recording decoded & resampled via FFmpeg."""
    global _WORKING_TERMUX_API_DIR
    ff_bin = shutil.which("ffmpeg")
    tmr_bin = shutil.which("termux-microphone-record")
    if not tmr_bin or not ff_bin:
        raise RuntimeError("termux-api backend requires both `termux-api` (`termux-microphone-record`) and `ffmpeg`.")

    ipc_ok, ipc_msg = probe_termux_api_ipc(timeout=5.0)
    if not ipc_ok:
        # Cold-started Termux:API app process can exceed 5s on very first launch; retry once
        ipc_ok, ipc_msg = probe_termux_api_ipc(timeout=5.0)
    if not ipc_ok:
        raise RuntimeError(ipc_msg)

    alt_candidates = _pick_termux_api_temp_candidates(".amr")
    primary_tmp = alt_candidates[0]

    ff_proc = subprocess.Popen(
        [
            ff_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-fflags",
            "nobuffer",
            "-flags",
            "low_delay",
            "-probesize",
            "128",
            "-analyzeduration",
            "0",
            "-f",
            "amr",
            "-i",
            "pipe:0",
            "-ac",
            str(channels),
            "-ar",
            str(rate),
            "-f",
            "s16le",
            "-acodec",
            "pcm_s16le",
            "-flush_packets",
            "1",
            "pipe:1",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    )

    stop_evt = threading.Event()
    err_box = [""]
    active_paths = [primary_tmp]

    def _feeder():
        global _WORKING_TERMUX_API_DIR
        try:
            # Clear any orphaned Termux:API recording left running from an earlier crash
            _run_quick([tmr_bin, "-q"], timeout=2.0)
            chosen_path = ""
            last_err = ""
            for idx, candidate_amr in enumerate(alt_candidates):
                if stop_evt.is_set() or ff_proc.poll() is not None:
                    return
                active_paths[0] = candidate_amr
                rc, out, err = _run_quick([tmr_bin, "-e", "amr_wb", "-l", "0", "-f", candidate_amr], timeout=5.5)
                msg = _parse_termux_api_output(out, err)
                if rc == 0 and msg and "already" in msg.lower():
                    _run_quick([tmr_bin, "-q"], timeout=2.0)
                    time.sleep(0.15)
                    rc, out, err = _run_quick([tmr_bin, "-e", "amr_wb", "-l", "0", "-f", candidate_amr], timeout=5.5)
                    msg = _parse_termux_api_output(out, err)

                if rc != 0 or (msg and any(tok in msg.lower() for tok in ("error", "denied", "permission"))):
                    last_err = msg or f"termux-microphone-record failed (exit {rc})"
                    _run_quick([tmr_bin, "-q"], timeout=1.5)
                    try:
                        if os.path.exists(candidate_amr):
                            os.unlink(candidate_amr)
                    except OSError:
                        pass
                    if idx + 1 < len(alt_candidates):
                        continue
                    err_box[0] = last_err
                    return

                wait_sec = 1.6 if idx + 1 < len(alt_candidates) else 3.8
                deadline = time.monotonic() + wait_sec
                while not stop_evt.is_set() and time.monotonic() < deadline:
                    if os.path.exists(candidate_amr) and os.path.getsize(candidate_amr) > 9:
                        chosen_path = candidate_amr
                        break
                    time.sleep(0.03)
                if chosen_path:
                    _WORKING_TERMUX_API_DIR = os.path.dirname(chosen_path)
                    break
                # Clean up failed path before trying /sdcard fallback
                _run_quick([tmr_bin, "-q"], timeout=1.5)
                try:
                    if os.path.exists(candidate_amr):
                        os.unlink(candidate_amr)
                except OSError:
                    pass
                last_err = (
                    "Termux:API created no audio data — grant Microphone permission in "
                    "Android Settings -> Apps -> Termux:API -> Permissions -> Microphone"
                )

            if not chosen_path:
                err_box[0] = last_err or "Termux:API created no audio data."
                return

            with open(chosen_path, "rb") as fh:
                while not stop_evt.is_set() and ff_proc.poll() is None:
                    chunk = fh.read(4096)
                    if chunk:
                        assert ff_proc.stdin is not None
                        ff_proc.stdin.write(chunk)
                        ff_proc.stdin.flush()
                    else:
                        time.sleep(0.015)
        except Exception as exc:  # noqa: BLE001
            err_box[0] = str(exc)
        finally:
            if ff_proc.stdin is not None:
                try:
                    ff_proc.stdin.close()
                except OSError:
                    pass

    def _cleanup():
        stop_evt.set()
        try:
            atexit.unregister(_cleanup)
        except Exception:
            pass
        _run_quick([tmr_bin, "-q"], timeout=2.0)
        for p in set(active_paths + alt_candidates):
            try:
                if p and os.path.exists(p):
                    os.unlink(p)
            except OSError:
                pass

    atexit.register(_cleanup)
    threading.Thread(target=_feeder, name="PhoneMic-TermuxApiFeeder", daemon=True).start()
    return CaptureStream(
        "termux-api",
        "Termux:API AMR-WB (16k mono)",
        rate,
        channels,
        hw_rate=16000,
        hw_channels=1,
        proc=ff_proc,
        on_close=_cleanup,
        error_fn=lambda: err_box[0],
        startup_timeout=8.5,
    )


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
    termux = is_termux_env()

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
            if termux and not src_name:
                errors.append("pulse: no Android mic source exposed (com.termux lacks RECORD_AUDIO)")
                continue
            src_dev = next((d for d in sources if d.device_id == src_name), None)
            hw_rate = src_dev.default_rate if src_dev is not None else rate
            hw_channels = src_dev.channels if src_dev is not None else ch
            pulse_latency_ms = 40 if rate <= 24000 else 10
            cmd = [
                "parec",
                "--raw",
                f"--rate={rate}",
                f"--channels={ch}",
                "--format=s16le",
                f"--latency-msec={pulse_latency_ms}",
            ]
            if src_name:
                cmd.append(f"--device={src_name}")
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
            label = src_name or "default PulseAudio mic"
            return CaptureStream(
                "pulse",
                label,
                rate,
                ch,
                hw_rate=hw_rate,
                hw_channels=hw_channels,
                proc=proc,
                startup_timeout=3.0,
            )

        if cand == "sox":
            sox_bin = shutil.which("rec") or shutil.which("sox")
            if not sox_bin:
                errors.append("sox: rec/sox not installed")
                continue
            if termux:
                ok_p, _ = _ensure_pulse_daemon(auto_start=True)
                if ok_p and not _select_pulse_source(device, _list_pulse_sources()):
                    errors.append("sox: no PulseAudio mic source on Termux")
                    continue
            if os.path.basename(sox_bin) == "rec":
                cmd = [sox_bin, "-q", "-t", "raw", "-r", str(rate), "-c", str(ch), "-e", "signed-integer", "-b", "16", "-L", "-"]
            else:
                cmd = [sox_bin, "-q", "-d", "-t", "raw", "-r", str(rate), "-c", str(ch), "-e", "signed-integer", "-b", "16", "-L", "-"]
            env = dict(os.environ)
            if device:
                env["AUDIODEV"] = device
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0, env=env)
            return CaptureStream("sox", device or os.path.basename(sox_bin), rate, ch, proc=proc)

        if cand == "ffmpeg":
            ff_bin = shutil.which("ffmpeg")
            if not ff_bin:
                errors.append("ffmpeg: ffmpeg not installed")
                continue
            pulse_ok, _ = _ensure_pulse_daemon(auto_start=True)
            if pulse_ok and (not termux or bool(_select_pulse_source(device, _list_pulse_sources()))):
                in_fmt = "pulse"
                in_dev = device or "default"
            elif not termux:
                in_fmt = "alsa"
                in_dev = device or "default"
            else:
                errors.append("ffmpeg: no PulseAudio mic source on Termux")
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

        if cand == "termux-api":
            try:
                return _open_termux_api_stream(rate, ch)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"termux-api: {exc}")
                continue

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
