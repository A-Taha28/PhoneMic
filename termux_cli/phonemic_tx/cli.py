"""CLI parser and subcommand dispatch for `phonemic` (PhoneMic Termux CLI)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict

from . import APP_NAME, CMD_NAME, DEFAULT_PORT, DEFAULT_VC_PORT, GITHUB_URL, VERSION
from .audio_backends import (
    format_backend_advice,
    inspect_environment,
    run_first_run_setup,
    run_mic_permission_assistant,
)
from .config import ConfigStore, DEFAULT_CONFIG
from .diagnostics import format_diagnostics, run_diagnostics
from .discovery import discover_receivers, get_local_interfaces
from .protocol import (
    SUPPORTED_SAMPLE_RATES,
    normalize_format_name,
    normalize_stream_key_hex,
    parse_target_uri,
    resolve_sample_rate,
)
from .settings_menu import render_config_summary, run_settings_menu
from .streamer import MicStreamer, StreamConfig
from .tui import run_interactive_tui
from .updater import UpdateError, perform_update
from .vc_protocol import RoomJoinError
from .voicechat import VoiceChatConfig, VoiceChatSession
from .voicechat_tui import prompt_voicechat_setup, run_voicechat_tui

SUBCOMMANDS = (
    "send",
    "voicechat",
    "vc",
    "config",
    "settings",
    "diagnostic",
    "diag",
    "diagnostics",
    "permission",
    "mic",
    "setup",
    "discover",
    "scan",
    "devices",
    "check",
    "doctor",
    "info",
    "update",
    "upgrade",
    "receive",
)


def _is_interactive_tty() -> bool:
    return bool(sys.stdin is not None and sys.stdin.isatty() and sys.stdout is not None and sys.stdout.isatty())


def _use_color(flag_no_color: bool = False, cfg: dict | None = None) -> bool:
    if flag_no_color or os.environ.get("NO_COLOR"):
        return False
    if cfg is not None and not cfg.get("color", True):
        return False
    return bool(sys.stdout is not None and sys.stdout.isatty())


def _build_send_parser(parser: argparse.ArgumentParser):
    parser.add_argument("target", nargs="?", help="Receiver IP, host:port, or phonemic:// pairing URI")
    parser.add_argument("--host", "-H", help="Receiver IP or hostname")
    parser.add_argument("--port", "-p", type=int, help=f"Receiver port (default: {DEFAULT_PORT})")
    parser.add_argument("--uri", help="Pairing URI (e.g. phonemic://192.168.1.42:5001?t=UDP)")
    parser.add_argument("--key", "-k", help="32-char hex stream authentication key (enables PM05)")
    parser.add_argument("--transport", "-t", choices=("udp", "tcp"), help="Transport protocol (udp or tcp)")
    parser.add_argument("--usb", action="store_true", help="Prioritize USB tethering / adb reverse targets")
    parser.add_argument("--scan", "--discover", action="store_true", help="Auto-discover receiver on network before connecting")
    parser.add_argument("--rate", "-r", type=int, choices=SUPPORTED_SAMPLE_RATES, help="Sample rate in Hz")
    parser.add_argument("--quality", "-q", choices=("studio", "balanced", "economy", "48k", "24k", "16k"), help="Audio quality preset")
    parser.add_argument("--format", "-f", dest="fmt", help="Sample format: pcm16, pcm8, pcm24, float32")
    parser.add_argument("--channels", "-c", type=int, choices=(1, 2), help="Channels: 1 (mono) or 2 (stereo)")
    parser.add_argument("--gain-db", "-g", type=float, help="Software preamp gain in dB (-12.0 to +12.0)")
    parser.add_argument("--backend", "-b", choices=("auto", "pulse", "sox", "ffmpeg", "termux-api", "sounddevice"), help="Audio capture backend")
    parser.add_argument("--device", "-d", help="Explicit input device / PulseAudio source name")
    parser.add_argument("--no-reconnect", action="store_true", help="Disable automatic reconnect on network drop")
    parser.add_argument("--no-wakelock", action="store_true", help="Do not acquire termux-wake-lock")
    parser.add_argument("--no-setup", action="store_true", help="Skip first-startup dependency prompt")
    parser.add_argument("--headless", action="store_true", help="Print periodic status lines instead of interactive ANSI UI")
    parser.add_argument("--json", action="store_true", help="Stream newline-delimited JSON telemetry")
    parser.add_argument("--no-color", action="store_true", help="Disable ANSI colors")
    parser.add_argument("--no-info", action="store_true", help="Start with the detailed info section collapsed")
    parser.add_argument("--no-save", action="store_true", help="Do not persist CLI options to config")
    parser.add_argument("--config", help="Override path to config.json")


def build_parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog=CMD_NAME,
        description=f"{APP_NAME} v{VERSION} - Stream phone mic audio from Termux to PhoneMic PC Receiver.",
    )
    root.add_argument("--version", "-V", action="version", version=f"{APP_NAME} {VERSION}")
    sub = root.add_subparsers(dest="command")

    p_send = sub.add_parser("send", help="Stream phone microphone to PC receiver (default)")
    _build_send_parser(p_send)

    p_cfg = sub.add_parser(
        "config",
        aliases=["settings"],
        help="Open interactive settings menu or get/set/show/reset configuration values",
    )
    p_cfg.add_argument("action", nargs="?", choices=("menu", "show", "list", "get", "set", "reset"), help="Config action (default: menu)")
    p_cfg.add_argument("key", nargs="?", help="Setting key (for get/set)")
    p_cfg.add_argument("value", nargs="?", help="Setting value (for set)")
    p_cfg.add_argument("--config", help="Override path to config.json")
    p_cfg.add_argument("--json", action="store_true", help="Output config as JSON")
    p_cfg.add_argument("--no-color", action="store_true", help="Disable ANSI colors")

    p_diag = sub.add_parser(
        "diagnostic",
        aliases=["diag", "diagnostics"],
        help="Run full system, mic permission, audio capture, network, and protocol diagnostics",
    )
    p_diag.add_argument("--usb", action="store_true", help="Prioritize USB/tether subnet during receiver scan")
    p_diag.add_argument("--no-mic", action="store_true", help="Skip live 0.3s microphone capture probe")
    p_diag.add_argument("--no-scan", action="store_true", help="Skip LAN receiver discovery probe")
    p_diag.add_argument("--config", help="Override path to config.json")
    p_diag.add_argument("--json", action="store_true", help="Output full diagnostic report as JSON")
    p_diag.add_argument("--no-color", action="store_true", help="Disable ANSI colors")

    p_perm = sub.add_parser(
        "permission",
        aliases=["mic"],
        help="Interactive microphone permission & Termux:API / non-Termux:API access assistant",
    )
    p_perm.add_argument("--backend", "-b", default="auto", choices=("auto", "pulse", "sox", "ffmpeg", "termux-api", "sounddevice"), help="Backend to probe")
    p_perm.add_argument("--non-interactive", action="store_true", help="Probe mic and print guidance without interactive prompts")

    p_setup = sub.add_parser("setup", help="Run dependency overview & interactive package installation prompt")
    p_setup.add_argument("--config", help="Override path to config.json")
    p_setup.add_argument("--non-interactive", action="store_true", help="Inspect dependencies without prompting")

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

    p_upd = sub.add_parser(
        "update",
        aliases=["upgrade"],
        help="Check GitHub Releases (or git checkout) and update PhoneMic Termux CLI",
    )
    p_upd.add_argument("--check", "-c", action="store_true", help="Check for updates without installing")
    p_upd.add_argument("--yes", "-y", action="store_true", help="Install update without confirmation prompt")
    p_upd.add_argument("--force", "-f", action="store_true", help="Reinstall even if already on the latest version")
    p_upd.add_argument("--repo", help="Override GitHub repository (owner/repo or URL)")
    p_upd.add_argument("--method", choices=("auto", "release", "git"), default="auto", help="Update method (default: auto)")
    p_upd.add_argument("--json", action="store_true", help="Output update status as JSON")
    p_upd.add_argument("--no-color", action="store_true", help="Disable ANSI colors")

    p_vc = sub.add_parser(
        "voicechat",
        aliases=["vc"],
        help="Start or join a multi-device Real-Time Voice Chat room over LAN",
    )
    p_vc.add_argument("--create", "--make", action="store_true", help="Make (host) a new room")
    p_vc.add_argument("--join", action="store_true", help="Join an existing room")
    p_vc.add_argument("--room", "-r", help="Room name")
    p_vc.add_argument("--password", "-P", default=None, help="Room password (optional when creating)")
    p_vc.add_argument("--name", "--nick", "-n", dest="nickname", help="Your display nickname")
    p_vc.add_argument("--host", "-H", default="", help="Optional explicit host IP when joining")
    p_vc.add_argument("--port", "-p", type=int, default=DEFAULT_VC_PORT, help=f"Room UDP port (default: {DEFAULT_VC_PORT})")
    p_vc.add_argument("--usb", action="store_true", help="Prioritize USB/tether subnet during room discovery")
    p_vc.add_argument("--backend", "-b", choices=("auto", "pulse", "sox", "ffmpeg", "termux-api", "sounddevice"), help="Audio capture backend")
    p_vc.add_argument("--device", "-d", help="Explicit input device / PulseAudio source name")
    p_vc.add_argument("--gain-db", "-g", type=float, help="Mic gain in dB (-12.0 to +12.0)")
    p_vc.add_argument("--gate-db", type=float, default=None, help="Optional Voice Activity Gate threshold in dB (e.g. -42)")
    p_vc.add_argument("--no-audio", action="store_true", help="Disable speaker playback output")
    p_vc.add_argument("--no-wakelock", action="store_true", help="Do not acquire termux-wake-lock")
    p_vc.add_argument("--no-setup", action="store_true", help="Skip first-startup dependency prompt")
    p_vc.add_argument("--headless", action="store_true", help="Print periodic status lines instead of ANSI UI")
    p_vc.add_argument("--json", action="store_true", help="Stream newline-delimited JSON room telemetry")
    p_vc.add_argument("--no-color", action="store_true", help="Disable ANSI colors")
    p_vc.add_argument("--no-info", action="store_true", help="Start with info panel collapsed")
    p_vc.add_argument("--no-save", action="store_true", help="Do not save nickname to config")
    p_vc.add_argument("--config", help="Override path to config.json")

    sub.add_parser("receive", help="Reserved for future Termux receiver mode")
    return root


def _normalize_argv(argv: list[str]) -> list[str]:
    if not argv:
        return ["send"]
    first = argv[0]
    if first in ("-h", "--help", "-V", "--version") or first in SUBCOMMANDS:
        return argv
    return ["send", *argv]


def _cmd_config(args) -> int:
    store = ConfigStore(args.config)
    cfg = store.load()
    color = _use_color(args.no_color, cfg)
    action = (args.action or ("show" if args.json else ("menu" if _is_interactive_tty() else "show"))).lower()

    if action == "menu":
        return run_settings_menu(store, color=color)

    if action in ("show", "list"):
        if args.json:
            print(json.dumps({"config_path": store.path, "config": cfg, "keys": list(DEFAULT_CONFIG.keys())}, indent=2))
            return 0
        print(render_config_summary(store, color=color))
        return 0

    if action == "get":
        if not args.key:
            print(f"Usage: {CMD_NAME} config get <key>", file=sys.stderr)
            return 2
        try:
            canon = store.resolve_key(args.key)
            val = store.get_value(canon)
        except KeyError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps({canon: val}))
        else:
            print(val)
        return 0

    if action == "set":
        if not args.key or args.value is None:
            print(f"Usage: {CMD_NAME} config set <key> <value>", file=sys.stderr)
            return 2
        try:
            canon, val = store.set_value(args.key, args.value)
        except (KeyError, ValueError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps({canon: val, "config_path": store.path}))
        else:
            print(f"Updated {canon} = {val!r} (saved to {store.path})")
        return 0

    if action == "reset":
        store.reset(keep_first_run=True)
        if args.json:
            print(json.dumps({"reset": True, "config": store.data}))
        else:
            print(f"Configuration reset to defaults ({store.path}).")
        return 0

    return 2


def _cmd_diagnostic(args) -> int:
    store = ConfigStore(args.config)
    cfg = store.load()
    rep = run_diagnostics(
        config_path=args.config,
        run_mic_probe=not args.no_mic,
        run_discovery=not args.no_scan,
        prefer_usb=bool(args.usb),
    )
    if args.json:
        payload = {
            "app": rep.app,
            "version": rep.version,
            "overall": rep.overall,
            "checks": [asdict(c) for c in rep.checks],
            "environment": rep.environment,
            "interfaces": rep.interfaces,
            "discovered_receivers": rep.discovered_receivers,
        }
        print(json.dumps(payload, indent=2))
        return 1 if rep.overall == "FAILED" else 0
    print(format_diagnostics(rep, color=_use_color(args.no_color, cfg)))
    return 1 if rep.overall == "FAILED" else 0


def _cmd_permission(args) -> int:
    interactive = (not args.non_interactive) and _is_interactive_tty()
    ok = run_mic_permission_assistant(interactive=interactive, backend=args.backend)
    return 0 if ok else 1


def _cmd_setup(args) -> int:
    store = ConfigStore(args.config)
    cfg = store.load()
    interactive = (not args.non_interactive) and _is_interactive_tty()
    rep = run_first_run_setup(interactive=interactive)
    cfg["first_run_done"] = True
    store.save()
    return 0 if rep.preferred_backend else 1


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
    print(f"\nConnect with: {CMD_NAME} --host {hits[0].ip} --port {hits[0].port}")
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
        "command": CMD_NAME,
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
            "has_termux_api_mic": rep.has_termux_api_mic,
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

    print(f"{APP_NAME} v{VERSION} ({CMD_NAME}) - Information")
    print("=" * 56)
    print(f"GitHub Repo     : {GITHUB_URL}")
    print(f"Config File     : {store.path}")
    print(f"Saved Target    : {cfg['host'] or '(auto-discover)'}:{cfg['port']} ({cfg['transport'].upper()}, {cfg['connection'].upper()})")
    print(f"Audio Profile   : {cfg['sample_rate']} Hz, {cfg['format']}, {cfg['channels']} ch, gain {cfg['gain_db']:+.1f} dB")
    print(f"Wire Protocols  : PM01 (48k) | PM02 (24k) | PM03 (16k) | PM04 (extended) | Raw TCP")
    print(f"Supported Rates : {', '.join(str(r) for r in SUPPORTED_SAMPLE_RATES)} Hz")
    print(f"Supported Fmts  : pcm16, pcm8, pcm24, float32 (1 or 2 channels)")
    print(f"Best Backend    : {rep.preferred_backend or f'None (run `{CMD_NAME} check`)'}")
    if rep.preferred_backend == "termux-api" or cfg.get("backend") == "termux-api":
        print("Capture Info    : Termux:API uses 16 kHz mono AMR-WB (upsampled by FFmpeg to stream rate)")
    print(f"Wake-Lock       : {'Available' if rep.has_wakelock else 'Unavailable (install termux-api)'}")
    print(f"Mic Permission  : Run `{CMD_NAME} permission` or `{CMD_NAME} diagnostic` to verify")
    if rep.device_model or rep.android_release:
        print(f"Android Device  : {rep.device_model or '?'} (Android {rep.android_release or '?'})")
    if rep.termux_audio_info:
        print(f"Android Audio   : {json.dumps(rep.termux_audio_info)}")
    if rep.termux_battery:
        bat = rep.termux_battery
        print(f"Battery         : {bat.get('percentage', '?')}% ({bat.get('status', '?')})")
    print("Local IPs       : " + (", ".join(f"{n.name}={n.ip}" for n in nics) if nics else "none"))
    return 0


def _cmd_update(args) -> int:
    interactive = _is_interactive_tty() and not args.json
    auto_yes = bool(args.yes)

    def _confirm(check_res) -> bool:
        if not interactive:
            return False
        if check_res.install_mode == "git":
            prompt_target = f"pull latest commits from https://github.com/{check_res.repo} (method: git)"
        else:
            prompt_target = (
                f"update {CMD_NAME} v{check_res.current_version} -> v{check_res.latest_version} "
                f"from https://github.com/{check_res.repo}"
            )
        print(f"\nReady to {prompt_target}.")
        if check_res.release and check_res.release.html_url:
            print(f"Release page : {check_res.release.html_url}")
        try:
            ans = input("Proceed with update? [Y/n]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return False
        return ans in ("", "y", "yes")

    if not args.json:
        target_label = args.repo or GITHUB_URL
        print(f"{APP_NAME} v{VERSION} - Checking for updates ({target_label})...", flush=True)

    try:
        check, apply_res = perform_update(
            check_only=bool(args.check),
            auto_yes=auto_yes,
            force=bool(args.force),
            repo=args.repo,
            method=args.method,
            confirm_fn=_confirm if interactive else None,
        )
    except (UpdateError, ValueError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"Update failed: {exc}", file=sys.stderr)
        return 1

    if args.json:
        payload = {
            "ok": True,
            "check": asdict(check),
            "result": asdict(apply_res) if apply_res is not None else None,
        }
        print(json.dumps(payload, indent=2))
        return 0

    print(f"Repository     : https://github.com/{check.repo}")
    print(f"Install Dir    : {check.install_dir} ({check.install_mode})")
    print(f"Installed Ver  : v{check.current_version}")
    if check.release is not None:
        print(f"Latest Release : {check.release.tag_name} ({check.release.html_url})")
    for note in check.notes:
        print(f"Note           : {note}")

    if args.check:
        if check.update_available:
            print(f"\nUpdate available: v{check.current_version} -> v{check.latest_version}")
            print(f"Run `{CMD_NAME} update` to install.")
        else:
            print(f"\nYou are up to date (v{check.current_version}).")
        return 0

    if apply_res is not None:
        print(f"\n{apply_res.detail}")
        if apply_res.updated:
            print(f"Run `{CMD_NAME} --version` to verify the new version.")
    return 0


def _cmd_send(args) -> int:
    store = ConfigStore(args.config)
    cfg = store.load()
    interactive = _is_interactive_tty() and not args.headless and not args.json

    if not cfg.get("first_run_done", False) and not args.no_setup and interactive:
        run_first_run_setup(interactive=True)
        cfg["first_run_done"] = True
        if not args.no_save:
            store.save()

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
    stream_key = str(cfg.get("stream_key") or "")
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
        if parsed.stream_key:
            stream_key = parsed.stream_key

    if args.key is not None:
        raw_k = str(args.key).strip()
        if raw_k == "":
            stream_key = ""
        else:
            norm_k = normalize_stream_key_hex(raw_k)
            if not norm_k:
                print("Configuration error: --key must be empty or a 32-character hexadecimal string", file=sys.stderr)
                return 2
            stream_key = norm_k

    prefer_usb = connection == "usb" or bool(args.usb)
    if args.scan or not host:
        if not args.json:
            mode_label = "USB/Tether" if prefer_usb else "Wi-Fi/LAN"
            print(f"Searching for PhoneMic PC Receiver on {mode_label} (port {port})...", flush=True)
        hits = discover_receivers(port=port, prefer_usb=prefer_usb, timeout=3.0)
        if not hits:
            print(
                f"Could not auto-detect a PhoneMic receiver on port {port}.\n"
                f"Pass --host <PC_IP> directly, check firewall rules on the PC, or run `{CMD_NAME} discover`.",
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
                "stream_key": stream_key,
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
        stream_key=stream_key,
    )
    extra_info = {
        "device_model": env_rep.device_model,
        "android_release": env_rep.android_release,
        "battery": env_rep.termux_battery,
        "is_termux": env_rep.is_termux,
        "termux_version": env_rep.termux_version,
        "python_version": env_rep.python_version,
        "config_path": store.path,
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


def _cmd_voicechat(args) -> int:
    if args.create and args.join:
        print("Error: Specify either --create/--make or --join, not both.", file=sys.stderr)
        return 2

    store = ConfigStore(args.config)
    cfg = store.load()
    interactive = _is_interactive_tty() and not args.headless and not args.json
    color = _use_color(args.no_color, cfg)

    if not cfg.get("first_run_done", False) and not args.no_setup and interactive:
        run_first_run_setup(interactive=True)
        cfg["first_run_done"] = True
        if not args.no_save:
            store.save()

    env_rep = inspect_environment(auto_start_pulse=True, include_termux_telemetry=False)
    req_backend = (args.backend or cfg.get("backend") or "auto").lower()
    if req_backend == "auto" and env_rep.preferred_backend is None:
        print(format_backend_advice(env_rep), file=sys.stderr)
        return 1

    preset_role = "host" if args.create else ("client" if args.join else None)
    gain_db = args.gain_db if args.gain_db is not None else float(cfg.get("gain_db", 0.0))
    input_device = args.device if args.device is not None else str(cfg.get("input_device") or "")
    wakelock = False if args.no_wakelock else bool(cfg.get("wakelock", True))

    fully_non_interactive = (not interactive) or (preset_role is not None and bool(args.room))

    while True:
        if fully_non_interactive:
            role = preset_role or "host"
            room_name = (args.room or "room-1").strip()
            password = args.password or ""
            nickname = (args.nickname or cfg.get("nickname") or "").strip()
        else:
            try:
                role, room_name, password, nickname = prompt_voicechat_setup(
                    preset_role=preset_role,
                    preset_room=args.room,
                    preset_password=args.password,
                    preset_nickname=args.nickname,
                    saved_nickname=str(cfg.get("nickname") or ""),
                    host=args.host,
                    port=int(args.port),
                    prefer_usb=bool(args.usb),
                    color=color,
                )
            except (EOFError, KeyboardInterrupt):
                print()
                return 0

        if nickname and not args.no_save and cfg.get("nickname") != nickname:
            cfg["nickname"] = nickname
            store.save()

        vc_cfg = VoiceChatConfig(
            role=role,
            mode="voicechat",
            room_name=room_name,
            password=password,
            nickname=nickname,
            device_model=env_rep.device_model,
            host=args.host,
            port=int(args.port),
            prefer_usb=bool(args.usb),
            backend=req_backend,
            input_device=input_device,
            gain_db=gain_db,
            wakelock=wakelock,
            no_audio=bool(args.no_audio),
            gate_db=args.gate_db,
        )
        session = VoiceChatSession(vc_cfg)
        try:
            if not args.json and role == "client":
                print(f"Connecting to room '{room_name}'...", flush=True)
            session.start()
            break
        except RoomJoinError as exc:
            if args.json:
                print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
                return 1
            print(f"\nFailed: {exc}", file=sys.stderr)
            if fully_non_interactive or not interactive:
                return 1
            try:
                again = input("Try again? [Y/n]: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                print()
                return 1
            if again not in ("", "y", "yes"):
                return 1
            # Clear room/password on retry if they entered interactively
            args.room = None
            args.password = None

    return run_voicechat_tui(
        session,
        headless=bool(args.headless),
        json_mode=bool(args.json),
        color=color,
        initial_info=(False if args.no_info else bool(cfg.get("show_info", True))),
    )


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(_normalize_argv(raw_argv))

    cmd = args.command or "send"
    if cmd == "send":
        return _cmd_send(args)
    if cmd in ("config", "settings"):
        return _cmd_config(args)
    if cmd in ("diagnostic", "diag", "diagnostics"):
        return _cmd_diagnostic(args)
    if cmd in ("permission", "mic"):
        return _cmd_permission(args)
    if cmd == "setup":
        return _cmd_setup(args)
    if cmd in ("discover", "scan"):
        return _cmd_discover(args)
    if cmd == "devices":
        return _cmd_devices(args)
    if cmd in ("check", "doctor"):
        return _cmd_check(args)
    if cmd == "info":
        return _cmd_info(args)
    if cmd in ("update", "upgrade"):
        return _cmd_update(args)
    if cmd in ("voicechat", "vc"):
        return _cmd_voicechat(args)
    if cmd == "receive":
        print(
            "Receiver mode in Termux CLI is planned for a future release.\n"
            "For PC/Linux receiving right now, use windows_receiver/phonemic_cli.py."
        )
        return 0
    parser.print_help()
    return 1
