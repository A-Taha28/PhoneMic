"""Interactive settings / configuration menu (`phonemic config`) for Termux CLI."""

from __future__ import annotations

from .audio_backends import AUDIO_SOURCES, get_audio_source_profile, inspect_environment, run_mic_permission_assistant
from .config import ConfigStore
from .discovery import discover_receivers
from .protocol import SUPPORTED_SAMPLE_RATES


def _c(color: bool, code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if color else text


def render_config_summary(store: ConfigStore, color: bool = True) -> str:
    d = store.data
    gain_str = f"{d['gain_db']:+.1f} dB"
    src_prof = get_audio_source_profile(d.get("audio_source", "standard"))
    meter_txt = f"meter={d['meter_style']}, info={'ON' if d['show_info'] else 'OFF'}, color={'ON' if d['color'] else 'OFF'}"
    lines = [
        _c(color, "1;36", "PhoneMic Settings & Configuration"),
        _c(color, "90", f"File: {store.path}"),
        _c(color, "90", "─" * 60),
        f"  [0] Audio Source      : {_c(color, '32', src_prof.label)} ({src_prof.code})",
        f"  [1] Target Host / IP  : {_c(color, '1;37', d['host'] or '(auto-discover)')}",
        f"  [2] Target Port       : {_c(color, '1;37', str(d['port']))}",
        f"  [3] Transport         : {_c(color, '36', d['transport'].upper())}",
        f"  [4] Connection Mode   : {_c(color, '36', d['connection'].upper())}",
        f"  [5] Sample Rate       : {_c(color, '32', str(d['sample_rate']) + ' Hz')}",
        f"  [6] Audio Format      : {_c(color, '32', d['format'])}",
        f"  [7] Channels          : {_c(color, '32', 'Stereo (2)' if d['channels'] == 2 else 'Mono (1)')}",
        f"  [8] Default Gain      : {_c(color, '33', gain_str)}",
        f"  [9] Capture Backend   : {_c(color, '36', d['backend'])} (device: {d['input_device'] or 'auto'})",
        f"  [A] Auto-Reconnect    : {'ON' if d['auto_reconnect'] else 'OFF'}",
        f"  [W] Termux Wake-Lock  : {'ON' if d['wakelock'] else 'OFF'}",
        f"  [V] Meter & Info UI   : {meter_txt}",
        _c(color, "90", "─" * 60),
        "  [F] Scan & Pick PC Receiver   [P] Mic Permission Assistant",
        "  [R] Reset to Defaults         [Q] Save & Exit",
    ]
    return "\n".join(lines)


def run_settings_menu(store: ConfigStore, color: bool = True, input_fn=input, print_fn=print) -> int:
    """Run an easy numbered configuration editor for Termux users."""
    store.load()
    while True:
        print_fn("")
        print_fn(render_config_summary(store, color=color))
        try:
            choice = input_fn("Choose setting [0-9, A, W, V, F, P, R, Q]: ").strip().lower()
        except EOFError:
            return 0

        if choice in ("q", "exit", ""):
            store.save()
            print_fn(_c(color, "32", f"Saved configuration to {store.path}"))
            return 0
        try:
            if choice == "0":
                cur_id = get_audio_source_profile(store.data.get("audio_source", "standard")).id
                print_fn("\nSelect Audio Source:")
                for idx, src in enumerate(AUDIO_SOURCES, start=1):
                    mark = _c(color, "32", " *") if src.id == cur_id else "  "
                    print_fn(f"{mark}[{idx}] {src.label:<21} ({src.code}) - {src.desc}")
                pick = input_fn("Choose [1-5] or source name (blank to cancel): ").strip()
                if pick:
                    if pick.isdigit() and 1 <= int(pick) <= len(AUDIO_SOURCES):
                        chosen_src = AUDIO_SOURCES[int(pick) - 1]
                        store.set_value("audio_source", chosen_src.id)
                    else:
                        _, saved_id = store.set_value("audio_source", pick)
                        chosen_src = get_audio_source_profile(saved_id)
                    print_fn(_c(color, "32", f"Audio source set to {chosen_src.label} ({chosen_src.code})."))
            elif choice == "1":
                val = input_fn("Enter PC IP/host (leave blank for auto-discover): ").strip()
                store.set_value("host", val)
            elif choice == "2":
                val = input_fn(f"Enter port (1-65535) [{store.data['port']}]: ").strip()
                if val:
                    store.set_value("port", val)
            elif choice == "3":
                cur = store.data["transport"]
                nxt = "tcp" if cur == "udp" else "udp"
                store.set_value("transport", nxt)
                print_fn(f"Transport switched to {nxt.upper()}.")
            elif choice == "4":
                cur = store.data["connection"]
                nxt = "usb" if cur == "wifi" else "wifi"
                store.set_value("connection", nxt)
                print_fn(f"Connection mode switched to {nxt.upper()}.")
            elif choice == "5":
                print_fn("Supported rates: " + ", ".join(str(r) for r in SUPPORTED_SAMPLE_RATES))
                val = input_fn("Enter rate (or studio / balanced / economy): ").strip()
                if val:
                    store.set_value("sample_rate", val)
            elif choice == "6":
                val = input_fn("Format [pcm16 / pcm8 / pcm24 / float32]: ").strip()
                if val:
                    store.set_value("format", val)
            elif choice == "7":
                nxt = 2 if store.data["channels"] == 1 else 1
                store.set_value("channels", nxt)
            elif choice == "8":
                val = input_fn("Gain in dB (-12.0 to +12.0): ").strip()
                if val:
                    store.set_value("gain_db", val)
            elif choice == "9":
                rep = inspect_environment(auto_start_pulse=False, include_termux_telemetry=False)
                print_fn("Backends: auto, " + ", ".join(f"{b.name}({'ok' if b.ready else 'no'})" for b in rep.backends))
                val = input_fn(f"Backend [{store.data['backend']}]: ").strip()
                if val:
                    store.set_value("backend", val)
                dev = input_fn(f"Input device override (blank = auto) [{store.data['input_device']}]: ").strip()
                if dev != "":
                    store.set_value("input_device", dev)
            elif choice == "a":
                store.set_value("auto_reconnect", not store.data["auto_reconnect"])
            elif choice == "w":
                store.set_value("wakelock", not store.data["wakelock"])
            elif choice == "v":
                order = ("spectrum", "wave", "bar")
                cur = store.data["meter_style"]
                nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "spectrum"
                store.set_value("meter_style", nxt)
                info_ans = input_fn(f"Show info panel by default? (y/n) [{'y' if store.data['show_info'] else 'n'}]: ").strip().lower()
                if info_ans in ("y", "n", "yes", "no"):
                    store.set_value("show_info", info_ans.startswith("y"))
                col_ans = input_fn(f"Enable ANSI colors? (y/n) [{'y' if store.data['color'] else 'n'}]: ").strip().lower()
                if col_ans in ("y", "n", "yes", "no"):
                    store.set_value("color", col_ans.startswith("y"))
            elif choice == "f":
                print_fn("Scanning network for PhoneMic PC Receiver...")
                hits = discover_receivers(port=store.data["port"], prefer_usb=(store.data["connection"] == "usb"), timeout=2.5)
                if not hits:
                    print_fn(_c(color, "33", "No receivers found."))
                else:
                    for idx, h in enumerate(hits, start=1):
                        print_fn(f"  [{idx}] {h.ip}:{h.port} (v{h.version}, {h.rtt_ms:.0f} ms)")
                    pick = input_fn("Pick number to save (blank to cancel): ").strip()
                    if pick.isdigit() and 1 <= int(pick) <= len(hits):
                        chosen = hits[int(pick) - 1]
                        store.set_value("host", chosen.ip)
                        store.set_value("port", chosen.port)
            elif choice == "p":
                run_mic_permission_assistant(interactive=True, backend=store.data["backend"], input_fn=input_fn, print_fn=print_fn)
            elif choice == "r":
                confirm = input_fn("Reset all settings to defaults? [y/N]: ").strip().lower()
                if confirm in ("y", "yes"):
                    store.reset(keep_first_run=True)
                    print_fn(_c(color, "32", "Defaults restored."))
            else:
                print_fn("Unknown option.")
        except Exception as exc:  # noqa: BLE001
            print_fn(_c(color, "31", f"Error: {exc}"))
