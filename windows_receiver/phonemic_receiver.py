#!/usr/bin/env python3
"""
PhoneMic Windows Receiver - launcher.

    python phonemic_receiver.py            GUI (default)
    python phonemic_receiver.py --cli      console mode
    python phonemic_receiver.py --check    environment / dependency check
    python phonemic_receiver.py --list-devices

The implementation lives in the `phonemic` package next to this file.
"""
import os
import sys
import json
import time
import atexit
import signal
import tempfile
import argparse
import traceback
import faulthandler

if not getattr(sys, "frozen", False):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from phonemic.const import VERSION, APP_NAME            # noqa: E402
from phonemic import system                             # noqa: E402
from phonemic.cli import run_interactive_dependency_fixer, list_devices, run_cli   # noqa: E402,F401  (re-exported for check_dependencies.py)


def message_box(text, title=APP_NAME, error=False):
    if system.IS_WIN:
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, text, title, 0x10 if error else 0x40)
            return
        except Exception:
            pass
    elif system.IS_LINUX and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        import shutil
        import subprocess
        try:
            if shutil.which("zenity"):
                flag = "--error" if error else "--info"
                subprocess.run(["zenity", flag, "--title", title, "--text", text], timeout=10)
                return
            if shutil.which("kdialog"):
                flag = "--error" if error else "--msgbox"
                subprocess.run(["kdialog", flag, text, "--title", title], timeout=10)
                return
        except Exception:
            pass
    if sys.stderr is not None:
        print(f"{title}: {text}", file=sys.stderr)


def _open_crash_file():
    candidates = [system.crash_log_path(), os.path.join(tempfile.gettempdir(), "phonemic_crash.log")]
    for path in candidates:
        try:
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            return open(path, "a", encoding="utf-8", buffering=1), path
        except OSError:
            continue
    return None, candidates[0]


def install_crash_handlers(rx_getter=lambda: None):
    fault_file, fault_path = _open_crash_file()
    if fault_file is not None:
        try:
            faulthandler.enable(file=fault_file, all_threads=True)
        except Exception:
            pass
    elif sys.stderr is not None:
        try:
            faulthandler.enable(all_threads=True)
        except Exception:
            pass

    def write(exc_type, exc, tb, where):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        entry = f"--- [{stamp}] {where} v{VERSION} ---\n{text}\n"
        wrote = False
        for path in (system.crash_log_path(), fault_path, os.path.join(tempfile.gettempdir(), "phonemic_crash.log")):
            try:
                parent = os.path.dirname(path)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with open(path, "a", encoding="utf-8") as f:
                    f.write(entry)
                wrote = True
                break
            except Exception:
                continue
        if not wrote and sys.stderr is not None:
            try:
                print(entry, file=sys.stderr)
            except Exception:
                pass
        rx = rx_getter()
        if rx is not None:
            rx.log.error(f"{where}: {exc!r}")
        return text

    def hook(exc_type, exc, tb):
        write(exc_type, exc, tb, "unhandled exception")
        message_box(f"An unexpected error occurred:\n\n{exc!r}\n\nDetails were saved to:\n{fault_path}", error=True)

    sys.excepthook = hook
    try:
        import threading
        threading.excepthook = lambda a: write(a.exc_type, a.exc_value, a.exc_traceback, f"thread {a.thread.name if a.thread else '?'}")
    except Exception:
        pass
    write._fault_file = fault_file
    return write


def parse_args(argv):
    p = argparse.ArgumentParser(prog="PhoneMicReceiver", description="Use your phone as a PC microphone.")
    p.add_argument("--cli", "--no-gui", action="store_true", help="run in the console without the GUI")
    p.add_argument("--check", action="store_true", help="check dependencies, audio devices, port and firewall")
    p.add_argument("--list-devices", action="store_true", help="list audio output devices and exit")
    p.add_argument("--selftest", action="store_true", help="check tray, shortcuts, firewall and other Windows features, then exit")
    def valid_port(val):
        try:
            p = int(val)
            if 1 <= p <= 65535:
                return p
        except Exception:
            pass
        raise argparse.ArgumentTypeError(f"Invalid port: '{val}'. Must be between 1 and 65535.")

    p.add_argument("--port", type=valid_port, help="listen on this port (1-65535, saved to settings)")
    p.add_argument("--require-auth", action="store_true", help="require HMAC-SHA256 PM05 authenticated streams (saved to settings)")
    p.add_argument("--key", type=str, default="", help="32-char hex stream authentication key (implies --require-auth)")
    p.add_argument("--minimized", action="store_true", help="start minimized")
    p.add_argument("--reset-config", action="store_true", help="reset settings to defaults (keeps your presets)")
    p.add_argument("--create-virtual-mic", action="store_true", help="create Linux PipeWire/PulseAudio PhoneMic virtual mic and exit")
    p.add_argument("--remove-virtual-mic", action="store_true", help="remove Linux PhoneMic virtual mic modules and exit")
    p.add_argument("--virtual-mic-status", action="store_true", help="show virtual microphone status and exit")
    p.add_argument("--ctl", type=str, default="", help="send control command to running instance (toggle-mute, ptt-down, ptt-up, show, status, quit)")
    p.add_argument("--open-firewall", action="store_true", help="open listening port in host firewall and exit")
    p.add_argument("--close-firewall", action="store_true", help="close dynamic PhoneMic firewall rules and exit")
    p.add_argument("--firewall-status", action="store_true", help="show host firewall status for listening port and exit")
    p.add_argument("--version", action="store_true", help="print version and exit")
    return p.parse_args(argv)


_CONSOLE_FLAGS = frozenset({
    "--cli", "--no-gui", "--check", "--list-devices", "--selftest", "--version",
    "--virtual-mic-status", "--create-virtual-mic", "--remove-virtual-mic",
    "--ctl", "--open-firewall", "--close-firewall", "--firewall-status",
    "-h", "--help",
})


def _ensure_windows_console(argv, force: bool = False, _is_win=None, _frozen=None, _k32=None, _open_fn=open) -> bool:
    """On frozen Windows GUI builds (`console=False`), attach/allocate a console for CLI invocations."""
    is_win = system.IS_WIN if _is_win is None else bool(_is_win)
    frozen = getattr(sys, "frozen", False) if _frozen is None else bool(_frozen)
    if not is_win or not frozen:
        return False
    if not force and not any(str(a).split("=", 1)[0] in _CONSOLE_FLAGS for a in (argv or ())):
        return False
    try:
        if _k32 is None:
            import ctypes
            _k32 = ctypes.windll.kernel32
        attached = bool(_k32.AttachConsole(-1))
        if not attached:
            attached = bool(_k32.AllocConsole())
        if attached:
            if sys.stdout is None:
                sys.stdout = _open_fn("CONOUT$", "w", encoding="utf-8", buffering=1)
            if sys.stderr is None:
                sys.stderr = _open_fn("CONOUT$", "w", encoding="utf-8", buffering=1)
            if sys.stdin is None:
                sys.stdin = _open_fn("CONIN$", "r", encoding="utf-8")
        return attached
    except Exception:
        return False


def main(argv=None):
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    _ensure_windows_console(raw_argv)
    args = parse_args(raw_argv)
    if args.version:
        print(f"{APP_NAME} {VERSION}")
        return 0
    if args.virtual_mic_status:
        from phonemic import virtual_mic
        st = virtual_mic.status()
        print(f"[{st.backend}] active={st.active}: {st.detail}")
        return 0 if st.active else 1
    if args.create_virtual_mic:
        from phonemic import virtual_mic
        ok, msg, _ = virtual_mic.create_virtual_mic()
        print(msg)
        return 0 if ok else 1
    if args.remove_virtual_mic:
        from phonemic import virtual_mic
        ok, msg = virtual_mic.remove_virtual_mic(session_only=False)
        print(msg)
        return 0 if ok else 1
    if args.ctl:
        from phonemic import ipc
        ok, resp = ipc.send_command(args.ctl)
        print(json.dumps(resp))
        return 0 if ok else 1
    if args.firewall_status:
        from phonemic.config import ConfigManager
        cfg_tmp = ConfigManager()
        port = args.port or cfg_tmp.data["network"]["port"]
        always = bool(cfg_tmp.data["network"].get("firewall_always_open", False))
        cfg_tmp.close()
        ok, label, detail = system.firewall_summary(port)
        mode = "always-open" if always else "dynamic"
        print(f"[{mode}] {label}: {detail}")
        return 0 if ok is not False else 1
    if args.open_firewall:
        from phonemic import firewall
        from phonemic.config import ConfigManager
        cfg_tmp = ConfigManager()
        port = args.port or cfg_tmp.data["network"]["port"]
        always = bool(cfg_tmp.data["network"].get("firewall_always_open", False))
        cfg_tmp.close()
        res = firewall.open_port(port, dynamic=(not always), interactive=True)
        print(res.message)
        return 0 if res.ok else 1
    if args.close_firewall:
        from phonemic import firewall
        from phonemic.config import ConfigManager
        cfg_tmp = ConfigManager()
        port = args.port or cfg_tmp.data["network"]["port"]
        cfg_tmp.close()
        res = firewall.close_port(port, dynamic=True, interactive=True)
        print(res.message)
        return 0 if res.ok else 1
    if args.check:
        return 0 if run_interactive_dependency_fixer() else 1
    if args.list_devices:
        return list_devices()
    if args.selftest:
        from phonemic import selftest
        results = selftest.run_selftest()
        print(selftest.format_results(results))
        return 1 if any(r.status == "fail" for r in results) else 0

    system.enable_dpi_awareness()
    use_gui = not args.cli
    if use_gui:
        try:
            import tkinter  # noqa: F401
        except Exception:
            _ensure_windows_console(raw_argv, force=True)
            print("tkinter is not available - falling back to console mode.")
            use_gui = False

    if not system.acquire_single_instance():
        if not system.signal_running_instance():        # the running copy brings its window to the front
            message_box("PhoneMic Receiver is already running.\n\nCheck your taskbar or the tray - a second copy cannot listen on the same port.")
        return 0

    from phonemic.config import ConfigManager, ensure_network_stream_key
    from phonemic.engine import Receiver
    from phonemic.wire import normalize_stream_key_hex

    holder = {}
    write_crash = install_crash_handlers(lambda: holder.get("rx"))
    cfg = ConfigManager()
    if args.reset_config:
        cfg.reset(keep_presets=True)
    if args.port:
        cfg.data["network"]["port"] = args.port
        cfg.save_soon()
    if args.key:
        norm_key = normalize_stream_key_hex(args.key)
        if not norm_key:
            print("Error: --key must be a 32-character hexadecimal string.", file=sys.stderr)
            cfg.close()
            return 2
        cfg.data["network"]["stream_key"] = norm_key
        cfg.data["network"]["require_auth"] = True
        cfg.save_soon()
    elif args.require_auth:
        cfg.data["network"]["require_auth"] = True
        ensure_network_stream_key(cfg.data["network"])
        cfg.save_soon()

    from phonemic import firewall, ipc
    system.set_timer_resolution(1, True)
    rx = Receiver(cfg)
    fw_mgr = firewall.FirewallSessionManager(log=lambda m: rx.log.info(m))
    rx.fw_manager = fw_mgr
    holder["rx"] = rx
    holder["app"] = None

    listen_port = cfg.data["network"]["port"]
    always_open = bool(cfg.data["network"].get("firewall_always_open", False))
    fw_mgr.on_start(listen_port, always_open=always_open, interactive=False)
    atexit.register(fw_mgr.on_exit)

    def _handle_ipc(verb):
        app_ref = holder.get("app")
        if app_ref is not None:
            return app_ref.handle_ipc_command(verb)
        if verb == "status":
            return {
                "state": rx.state(),
                "muted": bool(rx.paused),
                "monitoring": bool(rx.monitoring),
                "recording": bool(rx.recorder.active),
                "bypassed": bool(rx.processor.fx_bypass),
                "client_ip": rx.client_ip or "",
                "port": int(cfg.data["network"]["port"]),
            }
        if verb == "toggle-mute":
            return {"muted": bool(rx.toggle_pause())}
        if verb == "mute":
            if not rx.paused:
                rx.toggle_pause()
            return {"muted": True}
        if verb == "unmute":
            if rx.paused:
                rx.toggle_pause()
            return {"muted": False}
        if verb == "ptt-down":
            rx.set_ptt(True)
            return {"ptt": True}
        if verb == "ptt-up":
            rx.set_ptt(False)
            return {"ptt": False}
        if verb == "toggle-monitor":
            on, msg = rx.toggle_monitor()
            return {"monitoring": bool(on), "message": msg}
        if verb == "toggle-record":
            on, info = rx.toggle_recording()
            return {"recording": bool(on), "info": info}
        if verb == "toggle-bypass":
            rx.processor.fx_bypass = not rx.processor.fx_bypass
            return {"bypassed": bool(rx.processor.fx_bypass)}
        if verb == "quit":
            os.kill(os.getpid(), signal.SIGTERM)
            return {"quitting": True}
        return {"ok": False, "error": f"Unknown command: {verb}"}

    ipc_srv = ipc.IpcServer(_handle_ipc, log=lambda m: rx.log.warn(m))
    if system.IS_LINUX:
        ipc_srv.start()

    def _on_signal(_signum, _frame):
        app_ref = holder.get("app")
        if app_ref is not None:
            try:
                app_ref.post(app_ref.quit_app)
                return
            except Exception:
                pass
        raise KeyboardInterrupt()

    for _sig in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGINT", None)):
        if _sig is not None:
            try:
                signal.signal(_sig, _on_signal)
            except Exception:
                pass

    rx.start()
    try:
        if use_gui:
            from phonemic.gui import App
            app = App(rx, start_minimized=args.minimized or cfg.data["app"]["start_minimized"],
                      crash_writer=write_crash)
            holder["app"] = app
            app.root.report_callback_exception = lambda t, v, tb: write_crash(t, v, tb, "UI callback")
            app.run()
        else:
            run_cli(rx)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            ipc_srv.stop()
        except Exception:
            pass
        try:
            rx.stop()
        finally:
            try:
                fw_mgr.on_exit()
            except Exception:
                pass
            cfg.close()
            system.set_timer_resolution(1, False)
            try:
                faulthandler.disable()
            except Exception:
                pass
            ff = getattr(write_crash, "_fault_file", None)
            if ff is not None:
                try:
                    ff.close()
                except Exception:
                    pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
