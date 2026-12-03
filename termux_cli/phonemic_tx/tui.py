"""Color-coded, responsive ANSI studio dashboard, non-blocking key handler, and headless telemetry."""

from __future__ import annotations

import json
import os
import re
import select
import shutil
import sys
import threading
import time

from . import APP_NAME, VERSION
from .audio_backends import run_mic_permission_assistant
from .discovery import discover_receivers
from .settings_menu import run_settings_menu
from .streamer import MicStreamer, TelemetrySnapshot

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
CYAN = "\033[36m"
BRIGHT_CYAN = "\033[96m"
BLUE = "\033[34m"
BRIGHT_BLUE = "\033[94m"
GREEN = "\033[32m"
BRIGHT_GREEN = "\033[92m"
YELLOW = "\033[33m"
BRIGHT_YELLOW = "\033[93m"
RED = "\033[31m"
BRIGHT_RED = "\033[91m"
GRAY = "\033[90m"
WHITE = "\033[97m"

SPARK_BLOCKS = " ▁▂▃▄▅▆▇█"
WAVE_CHARS = " ▁▂▃▄▅▆▇█"
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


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


def _vis_len(text: str) -> int:
    return len(_ANSI_RE.sub("", text))


def _pad_ansi(text: str, width: int) -> str:
    vis = _vis_len(text)
    if vis < width:
        return text + (" " * (width - vis))
    if vis == width:
        return text
    # Trim plain characters if oversized while keeping reset safety
    plain = _ANSI_RE.sub("", text)
    if width <= 1:
        return plain[:width]
    return plain[: width - 1] + "…"


def _box_panel(title: str, body_lines: list[str], total_width: int, color: bool, accent: str = CYAN) -> list[str]:
    inner = max(12, total_width - 4)
    title_clean = f" {title} " if title else ""
    if title_clean:
        dashes = max(1, total_width - 3 - len(title_clean))
        top = _c(color, GRAY, "┌─") + _c(color, BOLD + accent, title_clean) + _c(color, GRAY, ("─" * dashes) + "┐")
    else:
        top = _c(color, GRAY, "┌" + ("─" * (total_width - 2)) + "┐")
    out = [top]
    for line in body_lines:
        out.append(_c(color, GRAY, "│ ") + _pad_ansi(line, inner) + _c(color, GRAY, " │"))
    out.append(_c(color, GRAY, "└" + ("─" * (total_width - 2)) + "┘"))
    return out


def _state_badge(state: str, color: bool) -> str:
    s = (state or "idle").lower()
    if s == "streaming":
        return _c(color, BOLD + BRIGHT_GREEN, "● STREAMING")
    if s == "muted":
        return _c(color, BOLD + BRIGHT_YELLOW, "◐ MUTED")
    if s in ("connecting", "starting"):
        return _c(color, BOLD + BRIGHT_CYAN, "◌ CONNECTING")
    if s == "reconnecting":
        return _c(color, BOLD + YELLOW, "↻ RECONNECTING")
    if s == "error":
        return _c(color, BOLD + BRIGHT_RED, "✖ ERROR")
    return _c(color, DIM, "■ STOPPED")


def _db_to_frac(db: float) -> float:
    return max(0.0, min(1.0, (float(db) + 60.0) / 60.0))


def _vu_bar(level: float, peak_hold_db: float, width: int, color: bool) -> str:
    w = max(12, int(width))
    clamped = max(0.0, min(1.0, float(level)))
    filled = int(round(clamped * w))
    hold_idx = int(round(_db_to_frac(peak_hold_db) * (w - 1))) if peak_hold_db > -59.0 else -1

    green_end = int(w * 0.65)
    yellow_end = int(w * 0.88)
    parts: list[str] = ["["]
    for i in range(w):
        if i == hold_idx and i >= filled:
            parts.append(_c(color, BOLD + WHITE, "│"))
        elif i < filled:
            if not color:
                parts.append("#")
            elif i < green_end:
                parts.append(BRIGHT_GREEN + "█")
            elif i < yellow_end:
                parts.append(BRIGHT_YELLOW + "█")
            else:
                parts.append(BRIGHT_RED + "█")
        else:
            parts.append(_c(color, GRAY, "░"))
    if color:
        parts.append(RESET)
    parts.append("]")
    return "".join(parts)


def _db_ruler(width: int, color: bool) -> str:
    w = max(12, int(width))
    buf = [" "] * (w + 2)
    for db, lbl in ((-60, "-60"), (-36, "-36"), (-18, "-18"), (-6, "-6"), (0, "0dB")):
        pos = 1 + int(round(_db_to_frac(db) * max(0, w - len(lbl))))
        for j, ch in enumerate(lbl):
            if pos + j < len(buf):
                buf[pos + j] = ch
    return _c(color, GRAY, "".join(buf))


def _spectrum_strip(bins: list[float], width: int, color: bool) -> str:
    n_bins = max(16, min(64, width))
    vals = []
    src = bins or [0.0] * 16
    for i in range(n_bins):
        idx = (i * len(src)) // n_bins
        vals.append(src[idx])
    chars = []
    for v in vals:
        lv = max(0.0, min(1.0, float(v)))
        idx = int(round(lv * (len(SPARK_BLOCKS) - 1)))
        ch = SPARK_BLOCKS[idx]
        if color:
            if lv > 0.85:
                chars.append(BRIGHT_RED + ch)
            elif lv > 0.55:
                chars.append(BRIGHT_YELLOW + ch)
            else:
                chars.append(BRIGHT_CYAN + ch)
        else:
            chars.append(ch)
    return "".join(chars) + (RESET if color else "")


def _wave_strip(wave: list[float], width: int, color: bool) -> str:
    n = max(12, min(64, width))
    src = wave or [0.0] * 32
    chars = []
    for i in range(n):
        v = src[(i * len(src)) // n]
        mag = max(0.0, min(1.0, abs(float(v)) * 1.4))
        idx = int(round(mag * (len(WAVE_CHARS) - 1)))
        chars.append(WAVE_CHARS[idx])
    return _c(color, BRIGHT_CYAN, "".join(chars))


def _wrap_help(items: list[str], width: int, color: bool) -> list[str]:
    lines: list[str] = []
    cur = ""
    for item in items:
        cand = item if not cur else f"{cur}  {item}"
        if _vis_len(cand) > width and cur:
            lines.append(cur)
            cur = item
        else:
            cur = cand
    if cur:
        lines.append(cur)
    return [line if color else line for line in lines]


def _build_meter_lines(snap: TelemetrySnapshot, meter_style: str, inner_w: int, color: bool) -> list[str]:
    bar_w = max(12, inner_w - 8)
    bar = _vu_bar(snap.level, snap.peak_hold_db, bar_w, color)
    ruler = _db_ruler(bar_w, color)

    peak_col = BRIGHT_RED if snap.peak_db >= -3.0 else (BRIGHT_YELLOW if snap.peak_db >= -12.0 else BRIGHT_GREEN)
    clip_badge = _c(color, BOLD + BRIGHT_RED, f"CLIP x{snap.clips}") if snap.clips > 0 else _c(color, GREEN, "NO CLIP")
    gain_col = BRIGHT_CYAN if snap.gain_db > 0 else (YELLOW if snap.gain_db < 0 else WHITE)
    crest = max(0.0, snap.peak_db - snap.rms_db)
    if snap.muted:
        sig_line = f"{_c(color, GRAY, 'Gate  ')} {_c(color, BOLD + YELLOW, 'PAUSED')} · Silenced (0 audio pkts)"
    else:
        sig_state = (
            _c(color, BRIGHT_RED, "HOT")
            if snap.peak_db >= -3.0
            else (_c(color, BRIGHT_GREEN, "ACTIVE") if snap.peak_db > -42.0 else _c(color, GRAY, "QUIET"))
        )
        sig_line = f"{_c(color, GRAY, 'Signal')} {sig_state} · Crest {crest:4.1f} dB · Hold {snap.peak_hold_db:5.1f} dB"

    lines = [
        f"{_c(color, BOLD + WHITE, 'PEAK')}  {bar}",
        f"      {ruler}",
        (
            f"Peak {_c(color, BOLD + peak_col, f'{snap.peak_db:5.1f}')} dB  "
            f"Hold {_c(color, WHITE, f'{snap.peak_hold_db:5.1f}')}  "
            f"RMS {_c(color, CYAN, f'{snap.rms_db:5.1f}')}"
        ),
        (
            f"Gain {_c(color, BOLD + gain_col, f'{snap.gain_db:+5.1f} dB')} "
            f"({_c(color, GRAY, f'{snap.gain_mult:.2f}x')})   "
            f"Headroom {clip_badge}"
        ),
        sig_line,
    ]

    if meter_style == "spectrum":
        spec_w = max(16, inner_w - 6)
        lines.append(f"{_c(color, CYAN, 'SPEC')}  {_spectrum_strip(snap.spectrum, spec_w, color)}")
    elif meter_style == "wave":
        wave_w = max(16, inner_w - 6)
        lines.append(f"{_c(color, CYAN, 'WAVE')}  {_wave_strip(snap.waveform, wave_w, color)}")
    return lines


def _build_stream_lines(snap: TelemetrySnapshot, color: bool) -> list[str]:
    ch_txt = "Stereo" if snap.channels == 2 else "Mono"
    sr_txt = f"{snap.sample_rate / 1000:.1f} kHz".replace(".0 kHz", " kHz")
    ver_txt = f" (PC v{snap.receiver_version})" if snap.receiver_version else ""
    drop_col = BRIGHT_RED if snap.packets_dropped > 0 else BRIGHT_GREEN
    sync_txt = _c(color, YELLOW, "PC Muted") if snap.remote_muted else _c(color, GREEN, "Sync Ready")
    reconn_txt = _c(color, GREEN, "ON") if snap.auto_reconnect else _c(color, GRAY, "OFF")
    total_attempted = max(1, snap.packets_sent + snap.packets_dropped)
    loss_pct = (snap.packets_dropped * 100.0) / total_attempted
    if snap.muted:
        tx_line = f"{_c(color, GRAY, 'TX Mode ')} {_c(color, YELLOW, 'Keepalive 0.8s')} · Muted"
    else:
        tx_line = f"{_c(color, GRAY, 'TX Mode ')} {_c(color, BRIGHT_GREEN, 'Live 10 ms/pkt')} · Loss {loss_pct:.2f}%"

    return [
        f"{_c(color, GRAY, 'Target  ')} {_c(color, BOLD + WHITE, f'{snap.host}:{snap.port}')}{_c(color, CYAN, ver_txt)}",
        f"{_c(color, GRAY, 'Format  ')} {_c(color, BRIGHT_CYAN, sr_txt)} · {snap.format_label} · {ch_txt}",
        f"{_c(color, GRAY, 'Frame   ')} {snap.frame_samples} smp (10 ms) · {snap.frame_bytes} B · {snap.estimated_kbps} kbps",
        f"{_c(color, GRAY, 'TX Rate ')} {_c(color, BRIGHT_GREEN, f'{snap.packet_rate_hz:5.1f} pkt/s')} · {_c(color, CYAN, f'{snap.actual_kbps:6.1f} kbps')}",
        tx_line,
        f"{_c(color, GRAY, 'Totals  ')} {snap.packets_sent:,} pkts · {fmt_bytes(snap.bytes_sent)} · Drops {_c(color, drop_col, str(snap.packets_dropped))}",
        f"{_c(color, GRAY, 'Link    ')} {snap.connection.upper()} · Reconnect {reconn_txt} ({snap.reconnects}) · {sync_txt}",
    ]


def _build_info_lines(snap: TelemetrySnapshot, extra_info: dict | None, color: bool) -> list[str]:
    if snap.local_ips:
        iface_str = ", ".join(f"{nic.name}:{nic.ip}" for nic in snap.local_ips[:4])
    else:
        iface_str = "unavailable"
    wl = _c(color, BRIGHT_GREEN, "Active") if snap.wakelock_active else _c(color, GRAY, "Off")
    hw_ch = "mono" if snap.capture_channels == 1 else "stereo"
    out_ch = "mono" if snap.channels == 1 else "stereo"
    if snap.capture_rate != snap.sample_rate or snap.capture_channels != snap.channels:
        rate_path = f"Mic {snap.capture_rate}Hz {hw_ch} -> Stream {snap.sample_rate}Hz {out_ch}"
    else:
        rate_path = f"Direct {snap.capture_rate} Hz {hw_ch}"
    pair_uri = f"phonemic://{snap.host}:{snap.port}?t={snap.transport.upper()}"
    lines = [
        f"{_c(color, GRAY, 'Capture ')} {_c(color, BRIGHT_CYAN, snap.backend_name or 'probing')} ({snap.capture_source or '-'}) · {rate_path}",
        f"{_c(color, GRAY, 'Local IP')} {iface_str} · URI {_c(color, DIM, pair_uri)}",
        f"{_c(color, GRAY, 'Guard   ')} WakeLock {wl} · Recoveries {snap.recoveries} · Status: {snap.status_message}",
    ]
    if extra_info:
        hw_parts = []
        if extra_info.get("device_model"):
            hw_parts.append(str(extra_info["device_model"]))
        if extra_info.get("android_release"):
            hw_parts.append(f"Android {extra_info['android_release']}")
        bat = extra_info.get("battery")
        if isinstance(bat, dict) and "percentage" in bat:
            bat_st = str(bat.get("status", "")).lower()
            hw_parts.append(f"Bat {bat['percentage']}%" + (f" ({bat_st})" if bat_st else ""))
        if extra_info.get("is_termux"):
            tv = str(extra_info.get("termux_version") or "").strip()
            hw_parts.append(f"Termux {tv}".strip())
        if extra_info.get("python_version"):
            hw_parts.append(f"Py {extra_info['python_version']}")
        if hw_parts:
            lines.append(f"{_c(color, GRAY, 'Device  ')} {' · '.join(hw_parts)}")
        if extra_info.get("config_path"):
            lines.append(f"{_c(color, GRAY, 'Config  ')} {_c(color, DIM, str(extra_info['config_path']))}")
    if snap.events:
        lines.append(f"{_c(color, GRAY, 'Events  ')} {_c(color, DIM, snap.events[-1])}")
        for ev in reversed(snap.events[:-1][-3:]):
            lines.append(f"         {_c(color, GRAY, ev)}")
    return lines


def render_dashboard(
    snap: TelemetrySnapshot,
    show_info: bool = True,
    meter_style: str = "spectrum",
    width: int | None = None,
    height: int | None = None,  # noqa: ARG001
    color: bool = True,
    extra_info: dict | None = None,
) -> str:
    """Render a color-coded, space-efficient Termux dashboard adapting cleanly to terminal width."""
    term_sz = shutil.get_terminal_size((80, 28))
    cols = max(42, min(132, int(width or term_sz.columns)))
    lines: list[str] = []

    badge = _state_badge(snap.state, color)
    proto_tag = _c(color, BOLD + BRIGHT_CYAN, f"[{snap.transport.upper()} · {snap.wire_mode}]")
    uptime = _c(color, WHITE, fmt_duration(snap.uptime_sec))
    title = _c(color, BOLD + WHITE, f"{APP_NAME} v{VERSION}")

    if cols >= 68:
        hdr_left = f"{badge}  {title}"
        hdr_right = f"{proto_tag}  {_c(color, GRAY, 'UP')} {uptime}"
        pad = max(2, cols - _vis_len(hdr_left) - _vis_len(hdr_right))
        lines.append(hdr_left + (" " * pad) + hdr_right)
    else:
        lines.append(f"{badge}  {proto_tag}  {_c(color, GRAY, 'UP')} {uptime}")
        lines.append(title)

    meter_lines = _build_meter_lines(snap, meter_style, (cols // 2) - 4 if cols >= 84 else cols - 4, color)
    stream_lines = _build_stream_lines(snap, color)

    if cols >= 84:
        left_w = cols // 2
        right_w = cols - left_w - 1
        # Recompute meter lines cleanly for exact left_w
        meter_lines = _build_meter_lines(snap, meter_style, left_w - 4, color)
        h_rows = max(len(meter_lines), len(stream_lines))
        while len(meter_lines) < h_rows:
            meter_lines.append("")
        while len(stream_lines) < h_rows:
            stream_lines.append("")
        left_box = _box_panel("INPUT SIGNAL", meter_lines, left_w, color, accent=BRIGHT_CYAN)
        right_box = _box_panel("STREAM & TELEMETRY", stream_lines, right_w, color, accent=BRIGHT_GREEN)
        for lb, rb in zip(left_box, right_box):
            lines.append(f"{lb} {rb}")
    else:
        lines.extend(_box_panel("INPUT SIGNAL", meter_lines, cols, color, accent=BRIGHT_CYAN))
        lines.extend(_box_panel("STREAM & TELEMETRY", stream_lines, cols, color, accent=BRIGHT_GREEN))

    if show_info:
        info_lines = _build_info_lines(snap, extra_info, color)
        lines.extend(_box_panel("DEVICE, NETWORK & EVENTS", info_lines, cols, color, accent=BRIGHT_BLUE))
    elif snap.last_event:
        lines.append(_c(color, DIM, f"Event: {snap.last_event}"))

    keys = [
        f"{_c(color, BOLD + BRIGHT_CYAN, '[M]')} Mute",
        f"{_c(color, BOLD + BRIGHT_CYAN, '[+/-]')} Gain",
        f"{_c(color, BOLD + BRIGHT_CYAN, '[0]')} 0dB",
        f"{_c(color, BOLD + BRIGHT_CYAN, '[I]')} Info",
        f"{_c(color, BOLD + BRIGHT_CYAN, '[V]')} Meter",
        f"{_c(color, BOLD + BRIGHT_CYAN, '[F]')} Find PC",
        f"{_c(color, BOLD + BRIGHT_CYAN, '[S]')} Config",
        f"{_c(color, BOLD + BRIGHT_CYAN, '[G]')} Mic Perm",
        f"{_c(color, BOLD + BRIGHT_CYAN, '[C]')} Clear",
        f"{_c(color, BOLD + BRIGHT_RED, '[Q]')} Quit",
    ]
    for hline in _wrap_help(keys, cols, color):
        lines.append(hline)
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
        "frame_samples": snap.frame_samples,
        "frame_bytes": snap.frame_bytes,
        "estimated_kbps": snap.estimated_kbps,
        "actual_kbps": round(snap.actual_kbps, 2),
        "gain_db": snap.gain_db,
        "muted": snap.muted,
        "remote_muted": snap.remote_muted,
        "backend": snap.backend_name,
        "capture_source": snap.capture_source,
        "capture_rate": snap.capture_rate,
        "capture_channels": snap.capture_channels,
        "receiver_version": snap.receiver_version,
        "packets_sent": snap.packets_sent,
        "bytes_sent": snap.bytes_sent,
        "packet_rate_hz": round(snap.packet_rate_hz, 2),
        "packets_dropped": snap.packets_dropped,
        "packets_suppressed": snap.packets_suppressed,
        "reconnects": snap.reconnects,
        "recoveries": snap.recoveries,
        "clips": snap.clips,
        "uptime_sec": round(snap.uptime_sec, 2),
        "peak_db": round(snap.peak_db, 2),
        "peak_hold_db": round(snap.peak_hold_db, 2),
        "rms_db": round(snap.rms_db, 2),
        "rms": round(snap.rms, 4),
        "wakelock_active": snap.wakelock_active,
        "local_ips": [{"name": n.name, "ip": n.ip, "kind": n.kind} for n in snap.local_ips],
    }


def _read_posix_key(wait_fn, read_fn, timeout: float = 0.08) -> str:
    """Read one logical key, swallowing ANSI/CSI/SS3 escape sequences (arrows, Home/End, F-keys)."""
    if not wait_fn(timeout):
        return ""
    ch = read_fn(1)
    if not ch:
        return ""
    if ch != "\x1b":
        return ch

    # Drain trailing escape sequence bytes cleanly so e.g. Right Arrow (\x1b[C) never triggers 'C'
    if wait_fn(0.015):
        nxt = read_fn(1)
        if nxt in ("[", "O"):
            for _ in range(16):
                if not wait_fn(0.015):
                    break
                b = read_fn(1)
                if not b:
                    break
                if ("A" <= b <= "Z") or ("a" <= b <= "z") or b == "~":
                    break
        else:
            # Drain any leftover short Meta sequence byte
            while wait_fn(0.005):
                if not read_fn(1):
                    break
    return ""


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
        self.restore()

    def restore(self):
        if self._fd is not None and self._old_attrs is not None:
            try:
                import termios

                termios.tcsetattr(self._fd, termios.TCSADRAIN, self._old_attrs)
            except Exception:
                pass
            self._fd = None
            self._old_attrs = None

    def reenter(self):
        if self._fd is None:
            self.__enter__()

    def poll_key(self, timeout: float = 0.08) -> str:
        if self._fd is None:
            time.sleep(timeout)
            return ""
        try:
            fd = self._fd
            return _read_posix_key(
                lambda t: bool(select.select([fd], [], [], t)[0]),
                lambda n: os.read(fd, n).decode("utf-8", errors="ignore"),
                timeout=timeout,
            )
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
                        f"| peak={snap.peak_db:.1f}dBFS hold={snap.peak_hold_db:.1f} gain={snap.gain_db:+.1f}dB "
                        f"| {snap.packets_sent} pkts ({snap.packet_rate_hz:.1f}/s, {snap.actual_kbps:.1f} kbps)",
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
                elif low == "s" and cfg_store is not None:
                    keys.restore()
                    sys.stdout.write("\033[?25h\033[2J\033[H")
                    sys.stdout.flush()
                    run_settings_menu(cfg_store, color=use_color)
                    show_info = bool(cfg_store.data.get("show_info", show_info))
                    meter_style = str(cfg_store.data.get("meter_style", meter_style))
                    use_color = bool(cfg_store.data.get("color", use_color) and not os.environ.get("NO_COLOR"))
                    streamer.set_gain_db(cfg_store.data.get("gain_db", streamer.cfg.gain_db))
                    if cfg_store.data.get("host") and (
                        cfg_store.data["host"] != streamer.cfg.host or int(cfg_store.data["port"]) != streamer.cfg.port
                    ):
                        streamer.retarget(cfg_store.data["host"], int(cfg_store.data["port"]))
                    sys.stdout.write("\033[?25l\033[2J")
                    sys.stdout.flush()
                    keys.reenter()
                elif low == "g":
                    keys.restore()
                    sys.stdout.write("\033[?25h\033[2J\033[H")
                    sys.stdout.flush()
                    run_mic_permission_assistant(interactive=True, backend=streamer.cfg.backend)
                    input("\nPress Enter to return to PhoneMic live view...")
                    sys.stdout.write("\033[?25l\033[2J")
                    sys.stdout.flush()
                    keys.reenter()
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
