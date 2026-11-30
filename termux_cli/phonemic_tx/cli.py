"""CLI parser and subcommand dispatch for PhoneMic Termux CLI."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict

from . import APP_NAME, DEFAULT_PORT, VERSION
from .audio_backends import format_backend_advice, inspect_environment
from .config import ConfigStore
from .discovery import discover_receivers, get_local_interfaces
from .protocol import (
    SUPPORTED_SAMPLE_RATES,
    normalize_format_name,
    parse_target_uri,
    resolve_sample_rate,
)
from .streamer import MicStreamer, StreamConfig
from .tui import run_interactive_tui

SUBCOMMANDS = ("send", "discover", "scan", "devices", "check", "doctor", "info", "receive")


def _build_send_parser(parser: argparse.ArgumentParser):
    parser.add_argument("target", nargs="?", help="Receiver IP, host:port, or phonemic:// pairing URI")
    parser.add_argument("--host", "-H", help="Receiver IP or hostname")
    parser.add_argument("--port", "-p", type=int, help=f"Receiver port (default: {DEFAULT_PORT})")
    parser.add_argument("--uri", help="Pairing URI (e.g. phonemic://192.168.1.42:5001?t=UDP)")
    parser.add_argument("--transport", "-t", choices=("udp", "tcp"), help="Transport protocol (udp or tcp)")
    parser.add_argument("--usb", action="store_true", help="Prioritize USB tethering / adb reverse targets")
    parser.add_argument("--scan", "--discover", action="store_true", help="Auto-discover receiver on network before connecting")
    parser.add_argument("--rate", "-r", type=int, choices=SUPPORTED_SAMPLE_RATES, help="Sample rate in Hz")
    parser.add_argument("--quality", "-q", choices=("studio", "balanced", "economy", "48k", "24k", "16k"), help="Audio quality preset")
    parser.add_argument("--format", "-f", dest="fmt", help="Sample format: pcm16, pcm8, pcm24, float32")
    parser.add_argument("--channels", "-c", type=int, choices=(1, 2), help="Channels: 1 (mono) or 2 (stereo)")
    parser.add_argument("--gain-db", "-g", type=float, help="Software preamp gain in dB (-12.0 to +12.0)")
    parser.add_argument("--backend", "-b", choices=("auto", "pulse", "sox", "ffmpeg", "sounddevice"), help="Audio capture backend")
    parser.add_argument("--device", "-d", help="Explicit input device / PulseAudio source name")
    parser.add_argument("--no-reconnect", action="store_true", help="Disable automatic reconnect on network drop")
    parser.add_argument("--no-wakelock", action="store_true", help="Do not acquire termux-wake-lock")
    parser.add_argument("--headless", action="store_true", help="Print periodic status lines instead of interactive ANSI UI")
    parser.add_argument("--json", action="store_true", help="Stream newline-delimited JSON telemetry")
    parser.add_argument("--no-color", action="store_true", help="Disable ANSI colors")
    parser.add_argument("--no-info", action="store_true", help="Start with the detailed info section collapsed")
    parser.add_argument("--no-save", action="store_true", help="Do not persist CLI options to config")
    parser.add_argument("--config", help="Override path to config.json")


def build_parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog="phonemic-termux",
        description=f"{APP_NAME} v{VERSION} - Stream phone mic audio from Termux to PhoneMic PC Receiver.",
    )
    root.add_argument("--version", "-V", action="version", version=f"{APP_NAME} {VERSION}")
    sub = root.add_subparsers(dest="command")

    p_send = sub.add_parser("send", help="Stream phone microphone to PC receiver (default)")
    _build_send_parser(p_send)

    p_disc = sub.add_parser("discover", aliases=["scan"], help="Scan network / USB for PhoneMic PC receivers")
    p_disc.add_argument("--port", "-p", type=int, default=DEFAULT_PORT, help=f"Receiver port (default: {DEFAULT_PORT})")
    p_disc.add_argument("--usb", action="store_true", help="Prioritize USB tethering / adb reverse subnet")
    p_disc.add_argument("--timeout", type=float, default=3.0, help="Discovery timeout in seconds (default: 3.0)")
    p_disc.add_argument("--json", action="store_true", help="Output discovery results as JSON")

    p_dev = sub.add_parser("devices", help="List available audio capture backends, sources, and local IPs")
    p_dev.add_argument("--json", action="store_true", help="Output devices as JSON")

    p_chk = sub.add_parser("check", aliases=["doctor"], help="Inspect Termux environment and suggest capture backends")
    p_chk.add_argument("--json", action="store_true", help="Output check report as JSON")

    p_inf = sub.add_parser("info", help="Show comprehensive device, network, protocol, and config info")
    p_inf.add_argument("--config", help="Override path to config.json")
    p_inf.add_argument("--json", action="store_true", help="Output info as JSON")

    sub.add_parser("receive", help="Reserved for future Termux receiver mode")
    return root


def _normalize_argv(argv: list[str]) -> list[str]:
    if not argv:
        return ["send"]
    first = argv[0]
    if first in ("-h", "--help", "-V", "--version") or first in SUBCOMMANDS:
        return argv
    return ["send", *argv]


def _cmd_discover(args) -> int:
    hits = discover_receivers(port=args.port, prefer_usb=args.usb, timeout=args.timeout)
    if args.json:
        print(json.dumps([asdict(h) for h in hits], indent=2))
        return 0 if hits else 1
    if not hits:
        print(f"No PhoneMic receiver found on port {args.port}.")
        print("Tips: Check PC Receiver is running, phone & PC share Wi-Fi/hotspot or USB tether, or use `adb reverse`.")
        return 1
    print(f"Found {len(hits)} PhoneMic receiver(s):")
    for h in hits:
        print(f"  * {h.ip}:{h.port}  (Receiver v{h.version}, {h.rtt_ms:.0f} ms)")
    print(f"\nConnect with: phonemic-termux send --host {hits[0].ip} --port {hits[0].port}")
    return 0


def _cmd_devices(args) -> int:
    rep = inspect_environment(auto_start_pulse=True, include_termux_telemetry=False)
    nics = get_local_interfaces()
    if args.json:
        payload = {
            "preferred_backend": rep.preferred_backend,
            "backends": [
                {
                    "name": b.name,
                    "label": b.label,
                    "available": b.available,
                    "ready": b.ready,
                    "reason": b.reason,
                    "devices": [asdict(d) for d in b.devices],
                }
                for b in rep.backends
            ],
            "interfaces": [asdict(n) for n in nics],
        }
        print(json.dumps(payload, indent=2))
        return 0

    print("Audio Capture Backends:")
    for b in rep.backends:
        mark = "[READY]" if b.ready else ("[FOUND]" if b.available else "[MISS ]")
        pref = " (preferred)" if b.name == rep.preferred_backend else ""
        print(f"  {mark} {b.label}{pref}: {b.reason}")
        for d in b.devices:
            tag = " [default]" if d.is_default else ""
            note = f" - {d.note}" if d.note else ""
            print(f"          device={d.device_id}  ({d.name}){tag}{note}")

    print("\nLocal Network Interfaces:")
    if not nics:
        print("  (none detected)")
    for n in nics:
        print(f"  {n.name:<10} {n.ip}/{n.prefix_len:<2} [{n.kind}]")
    return 0


def _cmd_check(args) -> int:
    rep = inspect_environment(auto_start_pulse=True, include_termux_telemetry=True)
    if args.json:
        print(json.dumps(asdict(rep), indent=2, default=str))
        return 0 if rep.preferred_backend else 1

    print(f"{APP_NAME} v{VERSION} - Environment Check")
    print("-" * 56)
    env_label = f"Termux {rep.termux_version}".strip() if rep.is_termux else f"Linux ({rep.platform})"
    print(f"Runtime : {env_label} | Python {rep.python_version}")
    if rep.device_model or rep.android_release:
        print(f"Device  : {rep.device_model or 'Unknown'} (Android {rep.android_release or '?'})")
    print(f"WakeLock: {'available (termux-wake-lock)' if rep.has_wakelock else 'not installed (optional)'}")
    print("\nCapture Backends (ranked):")
    for idx, b in enumerate(rep.backends, start=1):
        status = "READY" if b.ready else ("INSTALLED" if b.available else "MISSING")
        pref = " <- SELECTED" if b.name == rep.preferred_backend else ""
        print(f"  {idx}. {b.label:<26} [{status}]{pref} - {b.reason}")
    if rep.notes:
        print("\nNotes:")
        for note in rep.notes:
            print(f"  * {note}")
    if rep.preferred_backend is None:
        print()
        print(format_backend_advice(rep))
        return 1
    print(f"\nStatus: Ready to stream using '{rep.preferred_backend}' backend.")
    return 0


def _cmd_info(args) -> int:
    store = ConfigStore(args.config)
    cfg = store.load()
    rep = inspect_environment(auto_start_pulse=False, include_termux_telemetry=True)
    nics = get_local_interfaces()
    payload = {
        "app": APP_NAME,
        "version": VERSION,
        "config_path": store.path,
        "config": cfg,
        "supported_sample_rates": list(SUPPORTED_SAMPLE_RATES),
        "supported_formats": ["pcm16", "pcm8", "pcm24", "float32"],
        "wire_protocols": ["PM01 (48k)", "PM02 (24k)", "PM03 (16k)", "PM04 (extended)", "RAW TCP"],
        "environment": {
            "is_termux": rep.is_termux,
            "termux_version": rep.termux_version,
            "python_version": rep.python_version,
            "device_model": rep.device_model,
            "android_release": rep.android_release,
            "preferred_backend": rep.preferred_backend,
            "has_wakelock": rep.has_wakelock,
            "termux_audio_info": rep.termux_audio_info,
            "termux_battery": rep.termux_battery,
        },
        "backends": [
            {"name": b.name, "available": b.available, "ready": b.ready, "reason": b.reason}
            for b in rep.backends
        ],
        "interfaces": [asdict(n) for n in nics],
    }
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    print(f"{APP_NAME} v{VERSION} - Information")
    print("=" * 56)
    print(f"Config File     : {store.path}")
    print(f"Saved Target    : {cfg['host'] or '(auto-discover)'}:{cfg['port']} ({cfg['transport'].upper()}, {cfg['connection'].upper()})")
    print(f"Audio Profile   : {cfg['sample_rate']} Hz, {cfg['format']}, {cfg['channels']} ch, gain {cfg['gain_db']:+.1f} dB")
    print(f"Wire Protocols  : PM01 (48k) | PM02 (24k) | PM03 (16k) | PM04 (extended) | Raw TCP")
    print(f"Supported Rates : {', '.join(str(r) for r in SUPPORTED_SAMPLE_RATES)} Hz")
    print(f"Supported Fmts  : pcm16, pcm8, pcm24, float32 (1 or 2 channels)")
    print(f"Best Backend    : {rep.preferred_backend or 'None (run `phonemic-termux check`)'}")
    print(f"Wake-Lock       : {'Available' if rep.has_wakelock else 'Unavailable (install termux-api)'}")
    if rep.device_model or rep.android_release:
        print(f"Android Device  : {rep.device_model or '?'} (Android {rep.android_release or '?'})")
    if rep.termux_audio_info:
        print(f"Android Audio   : {json.dumps(rep.termux_audio_info)}")
    if rep.termux_battery:
        bat = rep.termux_battery
        print(f"Battery         : {bat.get('percentage', '?')}% ({bat.get('status', '?')})")
    print("Local IPs       : " + (", ".join(f"{n.name}={n.ip}" for n in nics) if nics else "none"))
    return 0


def _cmd_send(args) -> int:
    store = ConfigStore(args.config)
    cfg = store.load()

    # Check capture readiness early with clear suggestions if missing
    env_rep = inspect_environment(auto_start_pulse=True, include_termux_telemetry=True)
    req_backend = (args.backend or cfg["backend"] or "auto").lower()
    if req_backend == "auto" and env_rep.preferred_backend is None:
        print(format_backend_advice(env_rep), file=sys.stderr)
        return 1
    if req_backend != "auto":
        chosen = next((b for b in env_rep.backends if b.name == req_backend), None)
        if chosen is None or not chosen.available:
            print(f"Requested backend '{req_backend}' is not installed.\n\n{format_backend_advice(env_rep)}", file=sys.stderr)
            return 1

    host = args.host or cfg["host"]
    port = args.port or cfg["port"]
    transport = args.transport or cfg["transport"]
    connection = "usb" if args.usb else cfg["connection"]
    receiver_ver = ""

    raw_target = args.uri or args.target
    if raw_target:
        try:
            parsed = parse_target_uri(raw_target)
        except ValueError as exc:
            print(f"Invalid target: {exc}", file=sys.stderr)
            return 2
        host = parsed.host
        if parsed.port is not None:
            port = parsed.port
        if parsed.transport is not None and not args.transport:
            transport = parsed.transport

    prefer_usb = connection == "usb" or bool(args.usb)
    if args.scan or not host:
        if not args.json:
            mode_label = "USB/Tether" if prefer_usb else "Wi-Fi/LAN"
            print(f"Searching for PhoneMic PC Receiver on {mode_label} (port {port})...", flush=True)
        hits = discover_receivers(port=port, prefer_usb=prefer_usb, timeout=3.0)
        if not hits:
            print(
                f"Could not auto-detect a PhoneMic receiver on port {port}.\n"
                "Pass --host <PC_IP> directly, check firewall rules on the PC, or run `phonemic-termux discover`.",
                file=sys.stderr,
            )
            return 1
        host = hits[0].ip
        port = hits[0].port
        receiver_ver = hits[0].version
        if not args.json:
            print(f"Found receiver at {host}:{port} (v{receiver_ver})", flush=True)

    try:
        sample_rate = resolve_sample_rate(args.rate or cfg["sample_rate"], args.quality)
        fmt_name = normalize_format_name(args.fmt or cfg["format"])
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    channels = args.channels if args.channels is not None else cfg["channels"]
    gain_db = args.gain_db if args.gain_db is not None else cfg["gain_db"]
    gain_db = max(-12.0, min(12.0, float(gain_db)))
    auto_reconnect = False if args.no_reconnect else bool(cfg["auto_reconnect"])
    wakelock = False if args.no_wakelock else bool(cfg["wakelock"])
    input_device = args.device if args.device is not None else cfg["input_device"]

    if not args.no_save:
        cfg.update(
            {
                "host": host,
                "port": int(port),
                "transport": transport,
                "connection": connection,
                "sample_rate": sample_rate,
                "format": fmt_name,
                "channels": channels,
                "gain_db": gain_db,
                "backend": req_backend,
                "input_device": input_device,
                "auto_reconnect": auto_reconnect,
                "wakelock": wakelock,
            }
        )
        store.save()

    stream_cfg = StreamConfig(
        host=host,
        port=int(port),
        transport=transport,
        connection=connection,
        sample_rate=sample_rate,
        format=fmt_name,
        channels=channels,
        gain_db=gain_db,
        backend=req_backend,
        input_device=input_device,
        auto_reconnect=auto_reconnect,
        wakelock=wakelock,
        receiver_version=receiver_ver,
    )
    extra_info = {
        "device_model": env_rep.device_model,
        "android_release": env_rep.android_release,
        "battery": env_rep.termux_battery,
    }
    streamer = MicStreamer(stream_cfg)
    streamer.start()
    return run_interactive_tui(
        streamer,
        cfg_store=store,
        prefer_usb=prefer_usb,
        headless=bool(args.headless),
        json_mode=bool(args.json),
        color=(False if args.no_color else bool(cfg.get("color", True))),
        initial_info=(False if args.no_info else bool(cfg.get("show_info", True))),
        initial_meter=str(cfg.get("meter_style", "spectrum")),
        extra_info=extra_info,
        save_on_change=not args.no_save,
    )


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(_normalize_argv(raw_argv))

    cmd = args.command or "send"
    if cmd == "send":
        return _cmd_send(args)
    if cmd in ("discover", "scan"):
        return _cmd_discover(args)
    if cmd == "devices":
        return _cmd_devices(args)
    if cmd in ("check", "doctor"):
        return _cmd_check(args)
    if cmd == "info":
        return _cmd_info(args)
    if cmd == "receive":
        print(
            "Receiver mode in Termux CLI is planned for a future release.\n"
            "For PC/Linux receiving right now, use windows_receiver/phonemic_cli.py."
        )
        return 0
    parser.print_help()
    return 1
