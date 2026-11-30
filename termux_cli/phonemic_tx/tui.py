"""Responsive ANSI terminal dashboard, non-blocking key handler, and headless telemetry output."""

from __future__ import annotations

import json
import os
import select
import shutil
import sys
import threading
import time

from . import APP_NAME, VERSION
from .discovery import discover_receivers
from .streamer import MicStreamer, TelemetrySnapshot

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
CYAN = "\033[36m"
BRIGHT_CYAN = "\033[96m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
GRAY = "\033[90m"
WHITE = "\033[97m"

SPARK_BLOCKS = " ▁▂▃▄▅▆▇█"
WAVE_CHARS = " ▁▂▃▄▅▆▇█"


def fmt_duration(seconds: float) -> str:
    sec = max(0, int(seconds))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_bytes(n: int) -> str:
    val = float(max(0, int(n)))
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024.0 or unit == "GB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.1f} GB"


def _c(enabled: bool, code: str, text: str) -> str:
    return f"{code}{text}{RESET}" if enabled else text


def _state_badge(state: str, color: bool) -> str:
    s = (state or "idle").lower()
    if s == "streaming":
        return _c(color, BOLD + GREEN, "● STREAMING")
    if s == "muted":
        return _c(color, BOLD + YELLOW, "◐ MUTED")
    if s in ("connecting", "starting"):
        return _c(color, BOLD + CYAN, "◌ CONNECTING")
    if s == "reconnecting":
        return _c(color, BOLD + YELLOW, "↻ RECONNECTING")
    if s == "error":
        return _c(color, BOLD + RED, "✖ ERROR")
    return _c(color, DIM, "■ STOPPED")


def _vu_bar(level: float, width: int, color: bool) -> str:
    w = max(10, int(width))
    clamped = max(0.0, min(1.0, float(level)))
    filled = int(round(clamped * w))
    if not color:
        return "[" + ("#" * filled) + ("-" * (w - filled)) + "]"

    green_end = int(w * 0.65)
    yellow_end = int(w * 0.88)
    parts = ["["]
    for i in range(w):
        if i < filled:
            if i < green_end:
                parts.append(GREEN + "█")
            elif i < yellow_end:
                parts.append(YELLOW + "█")
            else:
                parts.append(RED + "█")
        else:
            parts.append(GRAY + "░")
    parts.append(RESET + "]")
    return "".join(parts)


def _spectrum_strip(bins: list[float], color: bool) -> str:
    chars = []
    for v in bins[:16]:
        idx = int(round(max(0.0, min(1.0, v)) * (len(SPARK_BLOCKS) - 1)))
        ch = SPARK_BLOCKS[idx]
        if color:
            if v > 0.85:
                chars.append(RED + ch)
            elif v > 0.55:
                chars.append(YELLOW + ch)
            else:
                chars.append(BRIGHT_CYAN + ch)
        else:
            chars.append(ch)
    return "".join(chars) + (RESET if color else "")


def _wave_strip(wave: list[float], width: int, color: bool) -> str:
    n = min(len(wave), max(12, width))
    step = max(1, len(wave) // max(1, n))
    samples = [wave[i] for i in range(0, len(wave), step)][:n]
    chars = []
    for v in samples:
        mag = max(0.0, min(1.0, abs(float(v)) * 1.4))
        idx = int(round(mag * (len(WAVE_CHARS) - 1)))
        chars.append(WAVE_CHARS[idx])
    s = "".join(chars)
    return _c(color, CYAN, s)


def _wrap_help(items: list[str], width: int) -> list[str]:
    lines: list[str] = []
    cur = ""
    for item in items:
        cand = item if not cur else f"{cur}  {item}"
        if len(cand) > width and cur:
            lines.append(cur)
            cur = item
        else:
            cur = cand
    if cur:
        lines.append(cur)
    return lines


def render_dashboard(
    snap: TelemetrySnapshot,
    show_info: bool = True,
    meter_style: str = "spectrum",
    width: int | None = None,
    color: bool = True,
    extra_info: dict | None = None,
) -> str:
    """Render a Termux-width-responsive dashboard string."""
    cols = max(42, min(92, int(width or shutil.get_terminal_size((64, 24)).columns)))
    sep = _c(color, GRAY, "─" * cols)
    lines: list[str] = []

    badge = _state_badge(snap.state, color)
    proto_tag = _c(color, BOLD + BRIGHT_CYAN, f"[{snap.transport.upper()} · {snap.wire_mode}]")
    title = _c(color, BOLD + WHITE, f"{APP_NAME} v{VERSION}")
    if cols >= 64:
        lines.append(f"{badge}  {title}  {proto_tag}")
    else:
        lines.append(f"{badge}  {proto_tag}")
        lines.append(title)

    ver_txt = f" (PC v{snap.receiver_version})" if snap.receiver_version else ""
    target_line = f"Target  {snap.host}:{snap.port}{ver_txt}"
    backend_txt = snap.backend_name or "probing..."
    if cols >= 66:
        lines.append(f"{target_line}   {_c(color, DIM, 'Backend:')} {backend_txt}")
    else:
        lines.append(target_line)
        lines.append(f"Backend {backend_txt}")

    lines.append(sep)

    # Audio meter + gain
    gain_txt = f"{snap.gain_db:+.1f} dB"
    db_txt = f"{snap.peak_db:5.1f} dBFS"
    bar_width = max(10, cols - 30)
    bar = _vu_bar(snap.level, bar_width, color)
    lines.append(f"MIC  {bar} {db_txt}  {gain_txt}")

    if meter_style == "spectrum":
        lines.append(f"SPEC {_spectrum_strip(snap.spectrum, color)}  {_c(color, DIM, f'RMS {snap.rms * 100:4.1f}%')}")
    elif meter_style == "wave":
        lines.append(f"WAVE {_wave_strip(snap.waveform, max(16, cols - 8), color)}")

    lines.append(sep)

    ch_txt = "Stereo" if snap.channels == 2 else "Mono"
    lines.append(f"AUDIO   {snap.sample_rate // 1000 if snap.sample_rate % 1000 == 0 else snap.sample_rate / 1000:.1f} kHz · {snap.format_label} · {ch_txt} · {snap.estimated_kbps} kbps".replace(".0 kHz", " kHz"))
    lines.append(
        f"TX      {snap.packets_sent:,} pkts · {snap.packet_rate_hz:5.1f}/s · {fmt_bytes(snap.bytes_sent)} · "
        f"{snap.packets_dropped} drops · {fmt_duration(snap.uptime_sec)}"
    )

    if show_info:
        lines.append(sep)
        lines.append(_c(color, BOLD + CYAN, "INFO & DEVICE DETAILS"))
        if snap.local_ips:
            iface_str = ", ".join(f"{nic.name}:{nic.ip}" for nic in snap.local_ips[:3])
        else:
            iface_str = "unavailable"
        lines.append(f"Local IP   {iface_str}")
        lines.append(f"Capture    {snap.backend_name or '-'} ({snap.capture_source or '-'})")
        wl = "Active" if snap.wakelock_active else "Off"
        lines.append(
            f"Link       {snap.connection.upper()} · Auto-Reconnect {'ON' if snap.reconnects >= 0 else 'OFF'} "
            f"(retries:{snap.reconnects}, rec:{snap.recoveries}) · WakeLock:{wl}"
        )
        lines.append(f"Remote     {snap.status_message} (PC mute sync ready)")
        if extra_info:
            model = extra_info.get("device_model") or ""
            android_ver = extra_info.get("android_release") or ""
            bat = extra_info.get("battery")
            hw_parts = []
            if model:
                hw_parts.append(model)
            if android_ver:
                hw_parts.append(f"Android {android_ver}")
            if isinstance(bat, dict) and "percentage" in bat:
                hw_parts.append(f"Bat {bat['percentage']}%")
            if hw_parts:
                lines.append(f"Device     {' · '.join(hw_parts)}")

    if snap.last_event:
        lines.append(_c(color, DIM, f"Event: {snap.last_event}"))

    lines.append(sep)
    keys = [
        "[M] Mute",
        "[+/-] Gain",
        "[0] 0dB",
        "[I] Info",
        "[V] Meter",
        "[F] Find PC",
        "[C] Clear",
        "[Q] Quit",
    ]
    for hline in _wrap_help(keys, cols):
        lines.append(_c(color, DIM, hline))
    return "\n".join(lines)


def snapshot_to_dict(snap: TelemetrySnapshot) -> dict:
    return {
        "state": snap.state,
        "status_message": snap.status_message,
        "host": snap.host,
        "port": snap.port,
        "transport": snap.transport,
        "connection": snap.connection,
        "wire_mode": snap.wire_mode,
        "sample_rate": snap.sample_rate,
        "format": snap.format,
        "channels": snap.channels,
        "estimated_kbps": snap.estimated_kbps,
        "gain_db": snap.gain_db,
        "muted": snap.muted,
        "remote_muted": snap.remote_muted,
        "backend": snap.backend_name,
        "capture_source": snap.capture_source,
        "receiver_version": snap.receiver_version,
        "packets_sent": snap.packets_sent,
        "bytes_sent": snap.bytes_sent,
        "packet_rate_hz": round(snap.packet_rate_hz, 2),
        "packets_dropped": snap.packets_dropped,
        "reconnects": snap.reconnects,
        "recoveries": snap.recoveries,
        "uptime_sec": round(snap.uptime_sec, 2),
        "peak_db": round(snap.peak_db, 2),
        "rms": round(snap.rms, 4),
        "wakelock_active": snap.wakelock_active,
        "local_ips": [{"name": n.name, "ip": n.ip, "kind": n.kind} for n in snap.local_ips],
    }


class _RawKeyReader:
    """Non-blocking single-key reader for POSIX terminals (Termux/Linux)."""

    def __init__(self):
        self._fd = None
        self._old_attrs = None

    def __enter__(self):
        if sys.stdin is not None and sys.stdin.isatty():
            try:
                import termios
                import tty

                self._fd = sys.stdin.fileno()
                self._old_attrs = termios.tcgetattr(self._fd)
                tty.setcbreak(self._fd)
            except Exception:
                self._fd = None
                self._old_attrs = None
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._fd is not None and self._old_attrs is not None:
            try:
                import termios

                termios.tcsetattr(self._fd, termios.TCSADRAIN, self._old_attrs)
            except Exception:
                pass

    def poll_key(self, timeout: float = 0.08) -> str:
        if self._fd is None:
            time.sleep(timeout)
            return ""
        try:
            r, _, _ = select.select([self._fd], [], [], timeout)
            if r:
                ch = os.read(self._fd, 1).decode("utf-8", errors="ignore")
                return ch
        except Exception:
            time.sleep(timeout)
        return ""


def _cycle_meter(cur: str) -> str:
    order = ("spectrum", "wave", "bar")
    try:
        return order[(order.index(cur) + 1) % len(order)]
    except ValueError:
        return "spectrum"


def run_interactive_tui(
    streamer: MicStreamer,
    cfg_store=None,
    prefer_usb: bool = False,
    headless: bool = False,
    json_mode: bool = False,
    color: bool = True,
    initial_info: bool = True,
    initial_meter: str = "spectrum",
    extra_info: dict | None = None,
    save_on_change: bool = True,
) -> int:
    """Run live TUI or headless telemetry loop until stopped."""
    show_info = bool(initial_info)
    meter_style = initial_meter
    scanning_lock = threading.Lock()
    scanning = False

    def trigger_rescan():
        nonlocal scanning
        with scanning_lock:
            if scanning:
                return
            scanning = True
        streamer.post_event("Scanning network for PhoneMic receiver...")

        def _worker():
            nonlocal scanning
            try:
                hits = discover_receivers(port=streamer.cfg.port, prefer_usb=prefer_usb, timeout=2.5)
                if hits:
                    best = hits[0]
                    streamer.retarget(best.ip, best.port, receiver_version=best.version)
                    if cfg_store is not None and save_on_change:
                        cfg_store.data["host"] = best.ip
                        cfg_store.data["port"] = best.port
                        cfg_store.save()
                else:
                    streamer.post_event("No receiver found during scan")
            finally:
                with scanning_lock:
                    scanning = False

        threading.Thread(target=_worker, daemon=True).start()

    if headless or json_mode or not (sys.stdout and sys.stdout.isatty()):
        try:
            while streamer.is_running:
                snap = streamer.snapshot()
                if json_mode:
                    print(json.dumps(snapshot_to_dict(snap)), flush=True)
                else:
                    print(
                        f"[{snap.state.upper()}] {snap.host}:{snap.port} ({snap.transport.upper()}/{snap.wire_mode}) "
                        f"| {snap.sample_rate}Hz {snap.format} {snap.channels}ch "
                        f"| peak={snap.peak_db:.1f}dBFS gain={snap.gain_db:+.1f}dB "
                        f"| {snap.packets_sent} pkts ({snap.packet_rate_hz:.1f}/s)",
                        flush=True,
                    )
                if snap.state in ("error", "stopped"):
                    break
                time.sleep(0.5 if json_mode else 1.0)
        except KeyboardInterrupt:
            pass
        finally:
            streamer.stop()
        snap = streamer.snapshot()
        return 1 if snap.state == "error" else 0

    use_color = bool(color and not os.environ.get("NO_COLOR"))
    sys.stdout.write("\033[?25l\033[2J")
    sys.stdout.flush()
    try:
        with _RawKeyReader() as keys:
            while True:
                snap = streamer.snapshot()
                frame = render_dashboard(
                    snap,
                    show_info=show_info,
                    meter_style=meter_style,
                    color=use_color,
                    extra_info=extra_info,
                )
                sys.stdout.write("\033[H" + frame + "\033[J")
                sys.stdout.flush()

                if snap.state in ("error", "stopped") and not streamer.is_running:
                    break

                ch = keys.poll_key(timeout=0.08)
                if not ch:
                    continue
                low = ch.lower()
                if low == "q":
                    break
                if low in ("m", "p"):
                    streamer.toggle_mute()
                elif ch in ("+", "="):
                    g = streamer.step_gain_db(1.0)
                    if cfg_store is not None and save_on_change:
                        cfg_store.data["gain_db"] = g
                        cfg_store.save()
                elif ch in ("-", "_"):
                    g = streamer.step_gain_db(-1.0)
                    if cfg_store is not None and save_on_change:
                        cfg_store.data["gain_db"] = g
                        cfg_store.save()
                elif ch == "0":
                    g = streamer.set_gain_db(0.0)
                    if cfg_store is not None and save_on_change:
                        cfg_store.data["gain_db"] = g
                        cfg_store.save()
                elif low in ("i", "h"):
                    show_info = not show_info
                    if cfg_store is not None and save_on_change:
                        cfg_store.data["show_info"] = show_info
                        cfg_store.save()
                elif low == "v":
                    meter_style = _cycle_meter(meter_style)
                    if cfg_store is not None and save_on_change:
                        cfg_store.data["meter_style"] = meter_style
                        cfg_store.save()
                elif low == "f":
                    trigger_rescan()
                elif low == "c":
                    streamer.reset_stats()
    except KeyboardInterrupt:
        pass
    finally:
        streamer.stop()
        sys.stdout.write("\033[?25h\n")
        sys.stdout.flush()

    snap = streamer.snapshot()
    if snap.state == "error":
        print(f"Error: {snap.status_message}", file=sys.stderr)
        return 1
    return 0
