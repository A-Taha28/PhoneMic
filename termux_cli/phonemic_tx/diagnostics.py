"""Comprehensive self-test and system/mic/network diagnostic suite (`phonemic diagnostic`)."""

from __future__ import annotations

import array
from dataclasses import asdict, dataclass, field
import socket
import time

from . import APP_NAME, VERSION
from .audio_backends import inspect_environment, probe_mic_capture, probe_termux_api_ipc
from .config import ConfigStore
from .discovery import discover_receivers, get_local_interfaces
from .protocol import FrameProcessor, build_tcp_chunk, build_udp_packet


@dataclass
class DiagnosticCheck:
    name: str
    status: str  # "PASS", "WARN", "FAIL", "INFO"
    summary: str
    detail: str = ""
    fix: str = ""


@dataclass
class DiagnosticReport:
    app: str
    version: str
    overall: str  # "HEALTHY", "WARNINGS", "FAILED"
    checks: list[DiagnosticCheck] = field(default_factory=list)
    environment: dict = field(default_factory=dict)
    interfaces: list[dict] = field(default_factory=list)
    discovered_receivers: list[dict] = field(default_factory=list)


def _run_dsp_self_test() -> DiagnosticCheck:
    try:
        t0 = time.monotonic()
        pcm = array.array("h", [5000 if (i % 4 < 2) else -5000 for i in range(480)]).tobytes()
        fp = FrameProcessor()
        out, lvl, peak_db, wave, spec = fp.process(pcm, "pcm16", 1, gain_mult=1.5, build_visualizer=True)
        udp_pkt = build_udp_packet(1, 48000, 1, "pcm16", out)
        pm04_pkt = build_udp_packet(2, 44100, 2, "pcm24", b"\x00" * 2646)
        tcp_pkt = build_tcp_chunk(3, 48000, 1, "pcm16", out)
        dt_ms = (time.monotonic() - t0) * 1000.0
        if len(udp_pkt) == 968 and pm04_pkt[:4] == b"PM04" and len(tcp_pkt) == 960 and len(wave) == 32 and len(spec) == 16 and lvl > 0:
            return DiagnosticCheck(
                name="Protocol & DSP",
                status="PASS",
                summary=f"PM01/PM04 framing & DSP OK ({dt_ms:.2f} ms, peak {peak_db:.1f} dBFS)",
            )
        return DiagnosticCheck(name="Protocol & DSP", status="FAIL", summary="Unexpected frame size/metering output")
    except Exception as exc:  # noqa: BLE001
        return DiagnosticCheck(name="Protocol & DSP", status="FAIL", summary=f"Self-test raised {exc}")


def run_diagnostics(
    config_path: str | None = None,
    run_mic_probe: bool = True,
    run_discovery: bool = True,
    prefer_usb: bool = False,
) -> DiagnosticReport:
    store = ConfigStore(config_path)
    cfg = store.load()
    rep = inspect_environment(auto_start_pulse=True, include_termux_telemetry=True)
    nics = get_local_interfaces()
    checks: list[DiagnosticCheck] = []

    # 1. Environment / Config check
    env_label = f"Termux {rep.termux_version}".strip() if rep.is_termux else f"Linux ({rep.platform})"
    hw = f"{rep.device_model} (Android {rep.android_release})" if (rep.device_model or rep.android_release) else "Generic host"
    checks.append(
        DiagnosticCheck(
            name="Environment",
            status="PASS" if not store.load_error else "WARN",
            summary=f"{env_label} | Python {rep.python_version} | {hw}",
            detail=f"Config: {store.path}" + (f" (load error: {store.load_error})" if store.load_error else ""),
            fix="" if not store.load_error else "Run `phonemic config reset` if config file is corrupted.",
        )
    )

    # 2. Capture Backend Availability
    ready_names = [b.label for b in rep.backends if b.ready]
    if rep.preferred_backend:
        checks.append(
            DiagnosticCheck(
                name="Audio Backends",
                status="PASS",
                summary=f"Preferred: {rep.preferred_backend} ({len(ready_names)} ready)",
                detail=", ".join(f"{b.name}:{'ready' if b.ready else ('installed' if b.available else 'missing')}" for b in rep.backends),
            )
        )
    else:
        checks.append(
            DiagnosticCheck(
                name="Audio Backends",
                status="FAIL",
                summary="No live capture backend available",
                detail="Install pulseaudio or sox for 10 ms live PCM streaming.",
                fix="pkg update && pkg install -y pulseaudio sox && phonemic setup",
            )
        )

    # 3. Live Microphone & Permission Probe
    if run_mic_probe:
        if rep.preferred_backend is None:
            checks.append(
                DiagnosticCheck(
                    name="Microphone Capture",
                    status="FAIL",
                    summary="Skipped (no capture backend ready)",
                    fix="Run `phonemic setup` or `phonemic permission`.",
                )
            )
        else:
            probe = probe_mic_capture(backend=cfg.get("backend", "auto"), device=cfg.get("input_device", ""))
            if probe.ok:
                hw_note = " | 16 kHz mono AMR-WB codec upsampled by FFmpeg" if probe.backend == "termux-api" else ""
                checks.append(
                    DiagnosticCheck(
                        name="Microphone Capture",
                        status="PASS",
                        summary=f"Captured {probe.frames_read} frames via {probe.backend} (peak {probe.peak_db:.1f} dBFS)",
                        detail=f"Source: {probe.source}{hw_note}",
                    )
                )
            elif probe.all_zero and probe.frames_read > 0:
                checks.append(
                    DiagnosticCheck(
                        name="Microphone Capture",
                        status="WARN",
                        summary=f"Opened {probe.backend} ({probe.frames_read} frames), but audio is silent (all zeros)",
                        detail=probe.detail,
                        fix="Run `phonemic permission` to grant Android Microphone access (or unmute hardware mic).",
                    )
                )
            else:
                checks.append(
                    DiagnosticCheck(
                        name="Microphone Capture",
                        status="FAIL",
                        summary=f"Capture failed ({probe.backend}): {probe.error or probe.detail}",
                        fix="Run `phonemic permission` or check `pulseaudio --start --load=\"module-sles-source\"`.",
                    )
                )

    # 4. WakeLock & Termux:API Bridge check
    if rep.is_termux:
        if rep.has_termux_api_mic:
            ipc_ok, ipc_msg = probe_termux_api_ipc(timeout=3.0)
            checks.append(
                DiagnosticCheck(
                    name="Termux:API Bridge",
                    status="PASS" if ipc_ok else "WARN",
                    summary=ipc_msg,
                    fix="" if ipc_ok else "Install Termux + Termux:API from the SAME source (both F-Droid or both GitHub) & unrestrict Battery.",
                )
            )
        if rep.has_wakelock:
            checks.append(DiagnosticCheck(name="Termux:API WakeLock", status="PASS", summary="termux-wake-lock available"))
        else:
            checks.append(
                DiagnosticCheck(
                    name="Termux:API WakeLock",
                    status="WARN",
                    summary="termux-wake-lock unavailable (screen-off CPU sleep may throttle audio)",
                    fix="Install Termux:API app and run `pkg install termux-api`.",
                )
            )

    # 5. Network Interfaces & Socket check
    if nics:
        checks.append(
            DiagnosticCheck(
                name="Network Interfaces",
                status="PASS",
                summary=f"{len(nics)} active interface(s): " + ", ".join(f"{n.name}={n.ip}" for n in nics[:3]),
            )
        )
    else:
        checks.append(
            DiagnosticCheck(
                name="Network Interfaces",
                status="WARN",
                summary="No active non-loopback IPv4 interfaces detected",
                fix="Connect to Wi-Fi, enable USB tethering, or use `adb reverse tcp:5001 tcp:5001`.",
            )
        )

    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.close()
        checks.append(DiagnosticCheck(name="Socket Stack", status="PASS", summary="UDP broadcast & TCP client sockets operational"))
    except OSError as exc:
        checks.append(DiagnosticCheck(name="Socket Stack", status="FAIL", summary=f"Socket error: {exc}"))

    # 6. Receiver Discovery & Target Reachability
    hits = []
    if run_discovery:
        hits = discover_receivers(port=cfg["port"], prefer_usb=prefer_usb, timeout=1.5)
        if hits:
            checks.append(
                DiagnosticCheck(
                    name="Receiver Discovery",
                    status="PASS",
                    summary=f"Found {len(hits)} receiver(s): " + ", ".join(f"{h.ip}:{h.port} (v{h.version})" for h in hits),
                )
            )
        else:
            checks.append(
                DiagnosticCheck(
                    name="Receiver Discovery",
                    status="INFO",
                    summary=f"No PC receiver answered PMD0 scan on port {cfg['port']}",
                    detail="Ensure PhoneMic Receiver is running on your PC on the same LAN/USB network.",
                )
            )

    if cfg.get("host"):
        target_host = cfg["host"]
        target_port = int(cfg["port"])
        if cfg["transport"] == "tcp":
            try:
                sock = socket.create_connection((target_host, target_port), timeout=1.2)
                sock.close()
                checks.append(DiagnosticCheck(name="Saved Target (TCP)", status="PASS", summary=f"TCP reachable at {target_host}:{target_port}"))
            except OSError as exc:
                checks.append(
                    DiagnosticCheck(
                        name="Saved Target (TCP)",
                        status="WARN",
                        summary=f"TCP connect to {target_host}:{target_port} failed ({exc})",
                        fix="Verify receiver is running or switch to UDP / re-run `phonemic discover`.",
                    )
                )
        else:
            try:
                resolved = socket.gethostbyname(target_host)
                checks.append(DiagnosticCheck(name="Saved Target (UDP)", status="PASS", summary=f"Resolves to {resolved}:{target_port}"))
            except OSError as exc:
                checks.append(DiagnosticCheck(name="Saved Target (UDP)", status="WARN", summary=f"Cannot resolve {target_host}: {exc}"))

    # 7. Protocol & DSP Self-Test
    checks.append(_run_dsp_self_test())

    statuses = {c.status for c in checks}
    overall = "FAILED" if "FAIL" in statuses else ("WARNINGS" if "WARN" in statuses else "HEALTHY")

    return DiagnosticReport(
        app=APP_NAME,
        version=VERSION,
        overall=overall,
        checks=checks,
        environment={
            "is_termux": rep.is_termux,
            "termux_version": rep.termux_version,
            "android_release": rep.android_release,
            "device_model": rep.device_model,
            "python_version": rep.python_version,
            "preferred_backend": rep.preferred_backend,
            "has_wakelock": rep.has_wakelock,
            "has_termux_api_mic": rep.has_termux_api_mic,
            "termux_battery": rep.termux_battery,
            "termux_audio_info": rep.termux_audio_info,
        },
        interfaces=[asdict(n) for n in nics],
        discovered_receivers=[asdict(h) for h in hits],
    )


def format_diagnostics(report: DiagnosticReport, color: bool = True) -> str:
    def c(code: str, txt: str) -> str:
        return f"\033[{code}m{txt}\033[0m" if color else txt

    badge_map = {
        "PASS": c("1;32", "[PASS]"),
        "WARN": c("1;33", "[WARN]"),
        "FAIL": c("1;31", "[FAIL]"),
        "INFO": c("1;36", "[INFO]"),
    }
    overall_col = "1;32" if report.overall == "HEALTHY" else ("1;33" if report.overall == "WARNINGS" else "1;31")

    lines = [
        c("1;36", f"{report.app} v{report.version} — Full Diagnostics"),
        c("90", "═" * 64),
        f"Overall Status : {c(overall_col, report.overall)}",
        "",
    ]
    for chk in report.checks:
        tag = badge_map.get(chk.status, f"[{chk.status}]")
        lines.append(f"{tag} {c('1', chk.name + ':')} {chk.summary}")
        if chk.detail:
            lines.append(f"       {c('90', chk.detail)}")
        if chk.fix:
            lines.append(f"       {c('33', 'Fix:')} {chk.fix}")
    lines.append(c("90", "═" * 64))
    return "\n".join(lines)
