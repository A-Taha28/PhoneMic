"""Ranked Termux/Linux audio capture backends, mic permission assistant, first-run setup, and WakeLock."""

from __future__ import annotations

import array
import json
import math
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field

from .protocol import frame_samples

BACKEND_ORDER = ("pulse", "sox", "ffmpeg", "sounddevice")

DEPENDENCY_CATALOG = (
    {
        "pkg": "pulseaudio",
        "binaries": ("parec", "pactl", "pulseaudio"),
        "role": "Recommended",
        "why": "Lowest-latency 10 ms real-time mic capture via Termux OpenSL ES (module-sles-source).",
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
        "role": "Optional",
        "why": "Alternative raw audio capture pipe and format bridge.",
    },
    {
        "pkg": "termux-api",
        "binaries": ("termux-microphone-record", "termux-wake-lock", "termux-audio-info"),
        "role": "Optional (Termux:API app)",
        "why": "Enables Android runtime mic permission prompt, CPU wake-lock, and battery/audio telemetry.",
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
        if pulse_ok and mic_sources:
            reason = f"Ready ({len(mic_sources)} mic source(s))"
            ready = True
        elif pulse_ok:
            reason = "PulseAudio running, but no mic source reported (check mic permission / module-sles-source)"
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
            "Termux:API `termux-microphone-record` is available (can prompt Android mic permission and test audio), "
            "while PulseAudio (`parec`) or SoX handles real-time 10 ms streaming."
        )
    if termux and preferred is None:
        notes.append("Run `phonemic permission` to request Android Microphone access or install a capture backend.")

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
        "What you need (choose at least one streaming backend):",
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
            "Note: `termux-microphone-record` (Termux:API) is installed and can request Android mic",
            "permission (`phonemic permission`), but writes files instead of 10 ms PCM streams.",
            "Install `pulseaudio` above for live PhoneMic streaming.",
        ])
    else:
        lines.extend([
            "",
            "Optional Termux:API (for runtime mic prompt, wake-lock & device telemetry):",
            "  Install the Termux:API Android app, then run: pkg install termux-api",
        ])
    if rep.is_termux:
        lines.extend([
            "",
            "If Termux lacks mic permission, run: phonemic permission",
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
    print_fn("PhoneMic streams 10 ms live PCM audio with Python stdlib (no heavy pip packages).")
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
    print_fn("  [2] Full Termux setup          (pulseaudio + sox + termux-api)")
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
        to_install = [p for p in ("pulseaudio", "sox", "termux-api") if not any(r["pkg"] == p and r["installed"] for r in rows)]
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
    rc, out, err = _run_quick(["dumpsys", "package", "com.termux"], timeout=2.5)
    if rc != 0 or not out:
        return None, (err or "cannot query package manager from non-shell UID").strip()
    has_decl = "android.permission.RECORD_AUDIO" in out
    if has_decl:
        if "android.permission.RECORD_AUDIO: granted=true" in out:
            return True, "RECORD_AUDIO declared and granted to com.termux"
        return True, "RECORD_AUDIO declared on com.termux (not yet granted)"
    return False, "com.termux APK manifest does not declare RECORD_AUDIO"


def probe_mic_capture(backend: str = "auto", device: str = "", duration_sec: float = 0.30) -> MicProbeResult:
    """Open live capture briefly and verify frames arrive and are not all zeros."""
    cap = None
    try:
        cap = open_capture_stream(backend=backend, rate=48000, channels=1, device=device)
        target_frames = max(3, int(round(duration_sec / 0.01)))
        frames = 0
        max_abs = 0
        for _ in range(target_frames):
            raw = cap.read_frame(timeout=1.2)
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
            perm_suspect = any(tok in err_tail.lower() for tok in ("permission", "denied", "not allowed", "open", "audio"))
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


def _prompt_termux_api_mic_permission(print_fn=print) -> tuple[bool, str]:
    """Trigger Android's runtime RECORD_AUDIO prompt via Termux:API if installed."""
    if not shutil.which("termux-microphone-record"):
        return False, "`termux-microphone-record` (termux-api) is not installed."
    fd, tmp_wav = tempfile.mkstemp(prefix="phonemic_perm_", suffix=".m4a")
    os.close(fd)
    try:
        os.unlink(tmp_wav)
    except OSError:
        pass
    print_fn("Triggering Termux:API microphone test — tap 'Allow' if Android prompts for Microphone access...")
    try:
        rc, out, err = _run_quick(["termux-microphone-record", "-l", "1", "-f", tmp_wav], timeout=10.0)
        time.sleep(0.4)
        _run_quick(["termux-microphone-record", "-q"], timeout=3.0)
        ok_file = os.path.exists(tmp_wav) and os.path.getsize(tmp_wav) > 0
        if rc == 0 and ok_file:
            return True, "Termux:API microphone permission is granted and recording succeeded."
        if rc == 124:
            return False, "Termux:API timed out (make sure the Termux:API Android companion app is installed and not battery-restricted)."
        detail = (err or out or f"exit code {rc}").strip()
        return False, f"Termux:API test did not record audio: {detail}"
    finally:
        try:
            if os.path.exists(tmp_wav):
                os.unlink(tmp_wav)
        except OSError:
            pass


def _open_android_app_permissions(package_name: str) -> tuple[bool, str]:
    if not shutil.which("am"):
        return False, "`am` command is unavailable in this environment."
    rc, _, err = _run_quick(
        ["am", "start", "-a", "android.settings.APPLICATION_DETAILS_SETTINGS", "-d", f"package:{package_name}"],
        timeout=4.0,
    )
    if rc == 0:
        return True, f"Opened Android App Settings for `{package_name}`. Go to Permissions -> Microphone -> Allow."
    return False, (err or f"Could not open Android Settings for {package_name}").strip()


def _try_root_grant_mic(package_name: str = "com.termux") -> tuple[bool, str]:
    if not shutil.which("su"):
        return False, "`su` (root) is not available."
    rc1, _, err1 = _run_quick(["su", "-c", f"pm grant {package_name} android.permission.RECORD_AUDIO"], timeout=4.0)
    rc2, _, err2 = _run_quick(["su", "-c", f"appops set {package_name} RECORD_AUDIO allow"], timeout=4.0)
    if rc1 == 0 or rc2 == 0:
        return True, f"Root permission/appops granted for {package_name}."
    return False, (err1 or err2 or "Root grant failed (package may not declare RECORD_AUDIO)").strip()


def run_mic_permission_assistant(
    interactive: bool = True,
    backend: str = "auto",
    input_fn=input,
    print_fn=print,
) -> bool:
    """Guide and attempt microphone permission acquisition both with and without Termux:API."""
    rep = inspect_environment(auto_start_pulse=True, include_termux_telemetry=False)
    print_fn("\033[1;36mPhoneMic Microphone Permission Assistant\033[0m")
    print_fn("\033[90m" + ("─" * 56) + "\033[0m")

    if rep.preferred_backend is not None:
        probe = probe_mic_capture(backend=backend)
        if probe.ok:
            print_fn(f"\033[32m[ OK ]\033[0m Live capture works via {probe.backend} ({probe.source}), peak {probe.peak_db:.1f} dBFS.")
            return True
        print_fn(f"\033[33m[WARN]\033[0m Capture probe ({probe.backend}) issue: {probe.detail or probe.error}")
    else:
        print_fn("\033[33m[WARN]\033[0m No live audio capture backend is ready yet.")

    declared, decl_msg = _check_termux_manifest_mic_declared()
    if declared is False:
        print_fn(f"\033[33mNote:\033[0m {decl_msg}.")
        print_fn("      Standard F-Droid/GitHub Termux APKs omit RECORD_AUDIO from their manifest,")
        print_fn("      so Android Settings will not show a Microphone toggle for Termux itself.")

    if not interactive:
        print_fn("\nAvailable permission paths:")
        print_fn("  * With Termux:API : run `phonemic permission` interactively to trigger Android's prompt.")
        print_fn("  * Without Termux:API: open Android Settings -> Apps -> Termux -> Permissions -> Microphone,")
        print_fn("    or grant via ADB/root (`pm grant` / `appops set`), or pair with Termux:API / external PULSE_SERVER.")
        return False

    while True:
        print_fn("\nChoose how to grant or fix microphone access:")
        if rep.has_termux_api_mic:
            print_fn("  [1] Trigger Termux:API runtime mic permission dialog (termux-microphone-record)")
            print_fn("  [2] Open Android App Settings for Termux:API (com.termux.api)")
        else:
            print_fn("  [1] Show how to install Termux:API (needed when Termux APK hides Mic permission)")
        print_fn("  [3] Open Android App Settings for Termux (com.termux -> Permissions -> Microphone)")
        if rep.binaries.get("su"):
            print_fn("  [4] Attempt root permission grant (su pm grant / appops set)")
        print_fn("  [5] Re-test live microphone capture now")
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
                if ok:
                    print_fn("Note: if `parec` inside plain Termux still reads silence because `com.termux` omits")
                    print_fn("RECORD_AUDIO, check option [3] or use Termux built with RECORD_AUDIO / USB/PULSE_SERVER.")
            else:
                print_fn("\nTo use Termux:API mic permission prompting:")
                print_fn("  1. Install the 'Termux:API' companion app (same source as Termux: F-Droid or GitHub).")
                print_fn("  2. In Termux, run: pkg install termux-api")
                print_fn("  3. Run `phonemic permission` again and choose option [1].")
        elif ans == "2" and rep.has_termux_api_mic:
            ok, msg = _open_android_app_permissions("com.termux.api")
            print_fn(msg)
        elif ans == "3":
            ok, msg = _open_android_app_permissions("com.termux")
            print_fn(msg)
            if ok:
                print_fn("If 'Microphone' is missing from Termux -> Permissions:")
                print_fn("  - Your Termux APK build does not declare RECORD_AUDIO in its AndroidManifest.")
                print_fn("  - Solutions: install Termux:API (companion app + `pkg install termux-api`),")
                print_fn("    use a Termux build that declares RECORD_AUDIO, or stream from an external PULSE_SERVER.")
        elif ans == "4" and rep.binaries.get("su"):
            ok, msg = _try_root_grant_mic("com.termux")
            print_fn(msg)
        elif ans == "5":
            rep = inspect_environment(auto_start_pulse=True, include_termux_telemetry=False)
            probe = probe_mic_capture(backend=backend)
            if probe.ok:
                print_fn(f"\033[32m[PASS]\033[0m Mic capture succeeded! ({probe.backend}, peak {probe.peak_db:.1f} dBFS)")
                return True
            print_fn(f"\033[31m[FAIL]\033[0m {probe.detail or probe.error}")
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
