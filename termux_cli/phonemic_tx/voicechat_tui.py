"""Interactive Make/Join wizard and responsive terminal UI for `phonemic voicechat` / `phonemic vc`."""

from __future__ import annotations

import getpass
import json
import shutil
import sys
import textwrap
import time
from dataclasses import asdict

from .tui import (
    BOLD,
    BRIGHT_CYAN,
    BRIGHT_GREEN,
    BRIGHT_RED,
    BRIGHT_YELLOW,
    CYAN,
    DIM,
    GRAY,
    GREEN,
    WHITE,
    YELLOW,
    _RawKeyReader,
    _box_panel,
    _c,
    _db_ruler,
    _pad_ansi,
    _vis_len,
    _vu_bar,
    _wrap_help,
    fmt_duration,
)
from .vc_protocol import PeerInfo, VoiceChatSnapshot, discover_rooms
from .voicechat import VoiceChatConfig, VoiceChatSession, default_nickname

ALT_SCREEN_ENTER = "\033[?1049h"
ALT_SCREEN_EXIT = "\033[?1049l"
CLEAR_SCREEN_HOME = "\033[H\033[2J"
CURSOR_HIDE = "\033[?25l"
CURSOR_SHOW = "\033[?25h"
BRIGHT_MAGENTA = "\033[95m"


def prompt_voicechat_setup(
    *,
    preset_role: str | None = None,
    preset_room: str | None = None,
    preset_password: str | None = None,
    preset_nickname: str | None = None,
    saved_nickname: str = "",
    host: str = "",
    port: int = 5002,
    prefer_usb: bool = False,
    color: bool = True,
    input_fn=input,
    password_fn=getpass.getpass,
    print_fn=print,
) -> tuple[str, str, str, str]:
    """Prompt user cleanly for Make/Join -> Nickname -> Room Name & Password.

    Returns `(role, room_name, password, nickname)`.
    """
    print_fn(_c(color, BOLD + BRIGHT_CYAN, "\nPhoneMic Real-Time Voice Chat"))
    print_fn(_c(color, GRAY, "--------------------------------------------------"))

    # 1. Room action: Make a room vs Join a room
    if preset_role:
        role = "host" if preset_role.lower() in ("host", "make", "create") else "client"
    else:
        print_fn("Choose room option:")
        print_fn(f"  {_c(color, BRIGHT_GREEN, '[1]')} Make a room")
        print_fn(f"  {_c(color, BRIGHT_CYAN, '[2]')} Join a room")
        while True:
            ans = (input_fn("Select option [1/2] (default 1): ") or "1").strip().lower()
            if ans in ("1", "m", "make", "create", "host"):
                role = "host"
                break
            if ans in ("2", "j", "join", "client"):
                role = "client"
                break
            print_fn("Please enter 1 to Make a room or 2 to Join a room.")

    # 2. Nickname (shared default from config or phone model)
    fallback_nick = (preset_nickname or saved_nickname or default_nickname()).strip()[:28]
    if preset_nickname:
        nickname = preset_nickname.strip()[:28]
    else:
        raw_nick = input_fn(f"\nYour nickname [{fallback_nick}]: ").strip()
        nickname = (raw_nick or fallback_nick)[:28]

    # 3. Room name & password
    if role == "host":
        if preset_room:
            room_name = preset_room.strip()[:32]
        else:
            raw_room = input_fn("Room name [room-1]: ").strip()
            room_name = (raw_room or "room-1")[:32]
        if preset_password is not None:
            password = preset_password
        else:
            password = password_fn("Room password (optional, press Enter for none): ")
    else:
        if preset_room is None and not host.strip():
            print_fn(_c(color, DIM, "\nScanning Wi-Fi/USB for nearby rooms..."))
            nearby = discover_rooms(port=port, timeout=0.9, prefer_usb=prefer_usb)
            if nearby:
                summary = ", ".join(
                    f"{r.room_name} ({'locked' if r.has_password else 'open'}, by {r.host_name})"
                    for r in nearby
                )
                print_fn(_c(color, BRIGHT_CYAN, f"Nearby rooms: {summary}"))
            else:
                print_fn(_c(color, DIM, "No rooms announced yet (you can still type the exact room name)."))

        if preset_room:
            room_name = preset_room.strip()[:32]
        else:
            while True:
                room_name = input_fn("Enter room name to join: ").strip()[:32]
                if room_name:
                    break
                print_fn("Room name cannot be empty when joining a room.")
        if preset_password is not None:
            password = preset_password
        else:
            password = password_fn("Enter room password (press Enter if none): ")

    return role, room_name, password, nickname


def _vc_state_badge(snap: VoiceChatSnapshot, color: bool, compact: bool = False) -> str:
    if snap.state == "closed":
        return _c(color, BOLD + BRIGHT_RED, "■ CLOSED" if compact else "■ ROOM CLOSED")
    if snap.muted:
        return _c(color, BOLD + BRIGHT_YELLOW, "◐ MUTED" if compact else "◐ MIC MUTED")
    return _c(color, BOLD + BRIGHT_GREEN, "● LIVE" if compact else "● OPEN MIC LIVE")


def _peer_status_badge(talking: bool, muted: bool, active_speaker: bool, color: bool, compact: bool = False) -> str:
    if muted:
        return _c(color, YELLOW, "[x]" if compact else "[x] MUTE")
    if active_speaker:
        return _c(color, BOLD + BRIGHT_GREEN, "[*]" if compact else "[*] ACTV")
    if talking:
        return _c(color, GREEN, "[>]" if compact else "[>] LIVE")
    return _c(color, CYAN, "[.]" if compact else "[.] IDLE")


def _wrap_prefixed(prefix: str, text: str, inner_w: int, color: bool, text_style: str = "") -> list[str]:
    """Wrap plain text under an exact prefix so lines never overflow or truncate mid-sentence."""
    prefix_len = len(prefix)
    body_w = max(8, inner_w - prefix_len)
    clean = " ".join((text or "").split())
    if not clean:
        return [prefix]
    chunks = textwrap.wrap(clean, width=body_w, break_long_words=True, break_on_hyphens=False) or [""]
    out: list[str] = []
    indent = " " * prefix_len
    for idx, chunk in enumerate(chunks):
        head = prefix if idx == 0 else indent
        val = _c(color, text_style, chunk) if text_style else chunk
        out.append(f"{head}{val}")
    return out


def _wrap_segments(label: str, segments: list[str], inner_w: int) -> list[str]:
    """Pack ANSI/plain segments onto minimal lines inside `inner_w`, never truncating keys."""
    if not segments:
        return [label.rstrip()]
    indent = " " * len(label)
    lines: list[str] = []
    cur = label + segments[0]
    for seg in segments[1:]:
        cand = f"{cur}  {seg}"
        if _vis_len(cand) <= inner_w:
            cur = cand
        else:
            lines.append(cur)
            cur = indent + seg
    lines.append(cur)
    return lines


def _build_room_lines(
    snap: VoiceChatSnapshot,
    inner_w: int,
    color: bool,
    *,
    show_ruler: bool = True,
    show_audio_hw: bool = True,
    show_tip: bool = True,
    compact_stats: bool = False,
    compact_room: bool = False,
) -> list[str]:
    lock_tag = "[LOCK]" if snap.has_password else "[OPEN]"
    role_tag = "HOST" if snap.role == "host" else "CLIENT"
    narrow = inner_w < 50
    wide = inner_w >= 72

    spk_txt = (
        _c(color, BRIGHT_RED, "MUTED")
        if snap.deafened
        else _c(color, BRIGHT_GREEN, f"ON {int(round(snap.speaker_volume * 100))}%")
    )
    active_plain = snap.active_speaker_name or "Quiet"
    active_txt = (
        _c(color, BOLD + BRIGHT_GREEN, active_plain)
        if snap.active_speaker_name
        else _c(color, DIM, active_plain)
    )

    lines: list[str] = []

    if wide:
        room_val = _c(color, BOLD + WHITE, "#" + snap.room_name)
        lines.extend(
            _wrap_segments(
                "Room   : ",
                [room_val, lock_tag, f"({role_tag} @ {snap.host_ip}:{snap.port})"],
                inner_w,
            )
        )
        lines.extend(
            _wrap_segments(
                "Voice  : ",
                [
                    _vc_state_badge(snap, color),
                    f"Self: {_c(color, BOLD, snap.self_nickname)}",
                    f"Active: {active_txt}",
                ],
                inner_w,
            )
        )
        meter_w = max(12, min(38, inner_w - 22))
        mic_bar = _vu_bar(snap.mic_level, snap.mic_peak_hold_db, meter_w, color)
        lines.append(f"Mic VU : {mic_bar} {snap.mic_db:5.1f} dB")
        if show_ruler:
            lines.append(f"         {_db_ruler(meter_w, color)}")
        lines.extend(
            _wrap_segments(
                "Levels : ",
                [f"Gain {snap.gain_db:+5.1f} dB", f"Speaker: {spk_txt}"],
                inner_w,
            )
        )
        if show_audio_hw:
            lines.extend(
                _wrap_segments(
                    "Audio  : ",
                    [f"Cap={snap.backend_name or '?'}", f"Out={snap.playback_name or '?'}"],
                    inner_w,
                )
            )
    elif not narrow:
        # Medium portrait width (~50..71 inner columns)
        lines.extend(
            _wrap_segments(
                "Room : ",
                [_c(color, BOLD + WHITE, "#" + snap.room_name), lock_tag, f"({role_tag})"],
                inner_w,
            )
        )
        lines.extend(
            _wrap_segments(
                "Net  : ",
                [f"{snap.host_ip}:{snap.port}", f"Me: {_c(color, BOLD, snap.self_nickname)}"],
                inner_w,
            )
        )
        lines.extend(
            _wrap_segments(
                "Mic  : ",
                [_vc_state_badge(snap, color, compact=True), f"Act: {active_txt}"],
                inner_w,
            )
        )
        meter_w = max(12, min(34, inner_w - 18))
        if inner_w >= 30:
            mic_bar = _vu_bar(snap.mic_level, snap.mic_peak_hold_db, meter_w, color)
            lines.append(f"VU   : {mic_bar} {snap.mic_db:5.1f}dB")
            if show_ruler:
                lines.append(f"       {_db_ruler(meter_w, color)}")
        else:
            lines.append(f"VU   : {snap.mic_db:5.1f} dB")
        lines.extend(
            _wrap_segments(
                "Lvls : ",
                [f"Gain {snap.gain_db:+4.1f}dB", f"Spk {spk_txt}"],
                inner_w,
            )
        )
        if show_audio_hw:
            lines.extend(
                _wrap_segments(
                    "Audio: ",
                    [f"Cap={snap.backend_name or '?'}", f"Out={snap.playback_name or '?'}"],
                    inner_w,
                )
            )
    else:
        # Ultra-compact phone width (< 50 inner columns)
        if compact_room:
            lines.extend(
                _wrap_segments(
                    "Rm: ",
                    [_c(color, BOLD + WHITE, "#" + snap.room_name), lock_tag],
                    inner_w,
                )
            )
            lines.extend(
                _wrap_segments(
                    "At: ",
                    [f"{snap.host_ip}:{snap.port}", role_tag],
                    inner_w,
                )
            )
            lines.extend(
                _wrap_segments(
                    "Mic:",
                    [_vc_state_badge(snap, color, compact=True), f"{snap.mic_db:4.0f}dB", f"Spk:{spk_txt}"],
                    inner_w,
                )
            )
        else:
            lines.extend(
                _wrap_segments(
                    "Rm: ",
                    [_c(color, BOLD + WHITE, "#" + snap.room_name), lock_tag, role_tag],
                    inner_w,
                )
            )
            lines.extend(
                _wrap_segments(
                    "At: ",
                    [f"{snap.host_ip}:{snap.port}", _c(color, BOLD, snap.self_nickname)],
                    inner_w,
                )
            )
            lines.extend(
                _wrap_segments(
                    "St: ",
                    [_vc_state_badge(snap, color, compact=True), f"Act:{active_txt}"],
                    inner_w,
                )
            )
            meter_w = inner_w - 14
            if meter_w >= 12:
                mic_bar = _vu_bar(snap.mic_level, snap.mic_peak_hold_db, meter_w, color)
                lines.append(f"VU: {mic_bar} {snap.mic_db:4.0f}dB")
            else:
                lines.append(f"Mic Level: {snap.mic_db:5.1f} dB")
            lines.extend(
                _wrap_segments(
                    "Lv: ",
                    [f"Gain {snap.gain_db:+.0f}dB", f"Spk:{spk_txt}"],
                    inner_w,
                )
            )
            if show_audio_hw:
                lines.extend(
                    _wrap_segments(
                        "HW: ",
                        [f"Cap={snap.backend_name or '?'}", f"Out={snap.playback_name or '?'}"],
                        inner_w,
                    )
                )

    if compact_stats and not compact_room:
        lines.extend(
            _wrap_segments(
                "Tx/Rx: ",
                [f"TX {snap.packets_tx}", f"RX {snap.packets_rx}", fmt_duration(snap.uptime_sec)],
                inner_w,
            )
        )
    if show_tip and not snap.deafened:
        lines.extend(_wrap_prefixed("Tip: ", "Use headphones on Termux to prevent speaker echo.", inner_w, color, DIM))
    return lines


def _rank_peers_for_display(peers: list[PeerInfo]) -> list[PeerInfo]:
    return sorted(
        peers,
        key=lambda p: (
            0 if p.active_speaker else 1,
            0 if p.is_self else 1,
            0 if p.is_host else 1,
            p.nickname.lower(),
            p.peer_id,
        ),
    )


def _build_peers_lines(
    snap: VoiceChatSnapshot,
    inner_w: int,
    color: bool,
    *,
    one_line_peers: bool = False,
    max_lines: int | None = None,
) -> list[str]:
    if not snap.peers:
        return [_c(color, DIM, "Waiting for room roster...")]

    wide = inner_w >= 72
    peers_sorted = snap.peers if max_lines is None else _rank_peers_for_display(snap.peers)
    lines: list[str] = []

    for idx, p in enumerate(peers_sorted):
        if max_lines is not None and len(lines) >= max_lines:
            remaining = len(peers_sorted) - idx
            if remaining > 0:
                if max_lines >= 2 and lines:
                    lines[-1] = _c(color, GRAY, f"... +{remaining + 1} more device(s)")
                elif max_lines == 1 and lines:
                    suffix = _c(color, GRAY, f" (+{remaining})")
                    if _vis_len(lines[0]) + _vis_len(suffix) <= inner_w:
                        lines[0] += suffix
                else:
                    lines.append(_c(color, GRAY, f"... +{remaining} more device(s)"))
            break

        badge = _peer_status_badge(p.talking, p.muted, p.active_speaker, color, compact=(inner_w < 44))
        name_part = p.nickname + (" (you)" if p.is_self else "")
        if p.is_host:
            name_part += " [H]" if inner_w < 54 else " [HOST]"
        lvl_txt = f"{p.level_db:4.0f}dB" if (p.talking and not p.muted) else "--"
        seen_txt = "local" if p.is_self else f"{p.last_seen_ago_ms / 1000.0:.1f}s"

        if wide and not one_line_peers:
            dev_part = f" · {p.device_model}" if p.device_model else ""
            right_plain = f"{p.ip:<15} seen:{seen_txt:<5} lvl:{lvl_txt:>6}"
            left_budget = max(18, inner_w - len(right_plain) - 2)
            left_full = f"{badge} {_c(color, BOLD, name_part)}{_c(color, DIM, dev_part)}"
            if _vis_len(left_full) > left_budget:
                # Drop device model before ever truncating peer nickname
                left_full = f"{badge} {_c(color, BOLD, name_part)}"
            lines.append(_pad_ansi(left_full, left_budget) + "  " + _c(color, GRAY, right_plain))
        elif one_line_peers:
            row_txt = f"{badge} {_c(color, BOLD, name_part)}"
            tail_txt = _c(color, GRAY, f" {lvl_txt}")
            if _vis_len(row_txt) + _vis_len(tail_txt) <= inner_w:
                lines.append(row_txt + tail_txt)
            else:
                lines.append(row_txt)
        else:
            dev_part = f" · {p.device_model}" if (p.device_model and inner_w >= 46) else ""
            top_line = f"{badge} {_c(color, BOLD, name_part)}{_c(color, DIM, dev_part)}"
            if _vis_len(top_line) > inner_w:
                top_line = f"{badge} {_c(color, BOLD, name_part)}"
            lines.append(top_line)
            sub = f"  {p.ip} | seen {seen_txt} | {lvl_txt}"
            if len(sub) > inner_w:
                sub = f"  {p.ip} | {lvl_txt}"
            lines.append(_c(color, GRAY, sub))

    return lines


def _build_vc_info_lines(snap: VoiceChatSnapshot, inner_w: int, color: bool, *, max_events: int = 4) -> list[str]:
    wl = _c(color, GREEN, "Active") if snap.wakelock_active else _c(color, GRAY, "Off")
    lines: list[str] = []
    lines.extend(
        _wrap_segments(
            "Stats : ",
            [f"TX {snap.packets_tx}", f"RX {snap.packets_rx}", f"Up {fmt_duration(snap.uptime_sec)}", f"WL:{wl}"],
            inner_w,
        )
    )
    lines.extend(_wrap_prefixed("Status: ", snap.status_message, inner_w, color))
    if max_events > 0 and snap.events:
        lines.append(_c(color, BRIGHT_CYAN, "Events:"))
        for ev in list(snap.events)[-max_events:]:
            lines.extend(_wrap_prefixed("  * ", ev, inner_w, color, GRAY))
    return lines


def render_vc_dashboard(
    snap: VoiceChatSnapshot,
    *,
    show_info: bool = True,
    width: int = 86,
    height: int = 40,
    color: bool = True,
) -> str:
    w = max(28, min(120, int(width)))
    inner = w - 4
    max_rows = max(12, int(height))

    if w >= 56:
        header_raw = _c(color, BOLD + BRIGHT_CYAN, "PhoneMic Voice Chat") + _c(color, GRAY, f" | {len(snap.peers)} connected")
    else:
        header_raw = _c(color, BOLD + BRIGHT_CYAN, "PhoneMic VC") + _c(color, GRAY, f" | {len(snap.peers)} peers")
    header = _pad_ansi(header_raw, w)

    controls = [
        "[Space/M] Mute",
        "[O] Speaker",
        "[+/-] Gain",
        "[ / ] Vol",
        "[I] Info",
        "[Q] Leave",
    ]
    footer_lines = _wrap_help(controls, w, color)

    def compose(
        *,
        show_ruler: bool,
        show_audio_hw: bool,
        show_tip: bool,
        include_info: bool,
        max_events: int,
        one_line_peers: bool,
        max_peer_lines: int | None,
        compact_room: bool = False,
    ) -> list[str]:
        out: list[str] = [header]
        room_lines = _build_room_lines(
            snap,
            inner,
            color,
            show_ruler=show_ruler,
            show_audio_hw=show_audio_hw,
            show_tip=show_tip,
            compact_stats=not include_info,
            compact_room=compact_room,
        )
        out.extend(_box_panel("Room & Audio", room_lines, w, color, accent=BRIGHT_CYAN))
        peer_lines = _build_peers_lines(
            snap,
            inner,
            color,
            one_line_peers=one_line_peers,
            max_lines=max_peer_lines,
        )
        out.extend(_box_panel(f"Devices ({len(snap.peers)})", peer_lines, w, color, accent=BRIGHT_GREEN))
        if include_info:
            info_lines = _build_vc_info_lines(snap, inner, color, max_events=max_events)
            out.extend(_box_panel("Info & Events", info_lines, w, color, accent=BRIGHT_MAGENTA))
        out.extend(footer_lines)
        return out

    # Step 1: try progressively more compact vertical profiles until everything fits `max_rows`
    attempts = [
        dict(show_ruler=True, show_audio_hw=True, show_tip=True, include_info=show_info, max_events=4, one_line_peers=False, max_peer_lines=None, compact_room=False),
        dict(show_ruler=False, show_audio_hw=True, show_tip=False, include_info=show_info, max_events=2, one_line_peers=False, max_peer_lines=None, compact_room=False),
        dict(show_ruler=False, show_audio_hw=False, show_tip=False, include_info=show_info, max_events=0, one_line_peers=False, max_peer_lines=None, compact_room=False),
        dict(show_ruler=False, show_audio_hw=False, show_tip=False, include_info=False, max_events=0, one_line_peers=False, max_peer_lines=None, compact_room=False),
        dict(show_ruler=False, show_audio_hw=False, show_tip=False, include_info=False, max_events=0, one_line_peers=True, max_peer_lines=None, compact_room=False),
        dict(show_ruler=False, show_audio_hw=False, show_tip=False, include_info=False, max_events=0, one_line_peers=True, max_peer_lines=None, compact_room=True),
    ]
    chosen: list[str] = []
    for cfg_kw in attempts:
        cand = compose(**cfg_kw)
        chosen = cand
        if len(cand) <= max_rows:
            break
    else:
        # Tight terminal height fallback: compute exact peer-line budget that fits `max_rows`
        base = compose(
            show_ruler=False,
            show_audio_hw=False,
            show_tip=False,
            include_info=False,
            max_events=0,
            one_line_peers=True,
            max_peer_lines=1,
            compact_room=True,
        )
        overhead = len(base) - 1
        peer_budget = max(1, max_rows - overhead)
        chosen = compose(
            show_ruler=False,
            show_audio_hw=False,
            show_tip=False,
            include_info=False,
            max_events=0,
            one_line_peers=True,
            max_peer_lines=peer_budget,
            compact_room=True,
        )
        if len(chosen) > max_rows:
            chosen = chosen[:max_rows]

    return "\n".join(chosen)


def voicechat_snapshot_to_dict(snap: VoiceChatSnapshot) -> dict:
    payload = asdict(snap)
    payload["mic_level"] = round(snap.mic_level, 4)
    payload["mic_db"] = round(snap.mic_db, 1)
    payload["speaker_db"] = round(snap.speaker_db, 1)
    payload["uptime_sec"] = round(snap.uptime_sec, 1)
    return payload


def run_voicechat_tui(
    session: VoiceChatSession,
    *,
    headless: bool = False,
    json_mode: bool = False,
    color: bool = True,
    initial_info: bool = True,
) -> int:
    is_tty = bool(sys.stdin is not None and sys.stdin.isatty() and sys.stdout is not None and sys.stdout.isatty())
    show_info = initial_info

    try:
        if json_mode or headless or not is_tty:
            last_emit = 0.0
            while not session._stop_event.is_set():
                now = time.monotonic()
                if now - last_emit >= (0.5 if json_mode else 2.0):
                    snap = session.snapshot()
                    if json_mode:
                        print(json.dumps(voicechat_snapshot_to_dict(snap)), flush=True)
                    else:
                        peers_str = ", ".join(
                            f"{p.nickname}{'*' if p.active_speaker else ''}" for p in snap.peers
                        )
                        print(
                            f"[VC] #{snap.room_name} ({len(snap.peers)} peers: {peers_str}) "
                            f"mic={snap.mic_db:+.1f}dB active={snap.active_speaker_name or 'none'}",
                            flush=True,
                        )
                    last_emit = now
                time.sleep(0.1)
            snap = session.snapshot()
            if snap.state == "closed":
                print(f"\n{snap.status_message}")
            return 0

        sys.stdout.write(ALT_SCREEN_ENTER + CURSOR_HIDE + CLEAR_SCREEN_HOME)
        sys.stdout.flush()
        with _RawKeyReader() as keys:
            last_draw = 0.0
            last_buf = ""
            last_size: tuple[int, int] | None = None
            force_draw = True
            while not session._stop_event.is_set():
                ch = keys.poll_key(timeout=0.08)
                if ch:
                    lo = ch.lower()
                    if ch in ("\x03", "\x04") or lo == "q":
                        break
                    elif ch == " " or lo == "m":
                        session.toggle_mute()
                    elif lo == "o":
                        session.toggle_deafen()
                    elif ch in ("+", "="):
                        session.step_gain_db(+1.0)
                    elif ch in ("-", "_"):
                        session.step_gain_db(-1.0)
                    elif ch == "]":
                        session.step_volume(+0.10)
                    elif ch == "[":
                        session.step_volume(-0.10)
                    elif lo in ("i", "h"):
                        show_info = not show_info
                    last_draw = 0.0
                    force_draw = True

                term = shutil.get_terminal_size((86, 26))
                cur_size = (term.columns, term.lines)
                if cur_size != last_size:
                    last_size = cur_size
                    force_draw = True

                now = time.monotonic()
                if force_draw or now - last_draw >= 0.12:
                    snap = session.snapshot()
                    frame = render_vc_dashboard(
                        snap,
                        show_info=show_info,
                        width=term.columns,
                        height=term.lines,
                        color=color,
                    )
                    buf = "\033[H" + "\033[K\n".join(frame.splitlines()) + "\033[K\033[J"
                    if force_draw or buf != last_buf:
                        sys.stdout.write(buf)
                        sys.stdout.flush()
                        last_buf = buf
                        force_draw = False
                    last_draw = now
        snap = session.snapshot()
        return 0 if snap.state != "error" else 1
    except KeyboardInterrupt:
        return 0
    finally:
        if is_tty and not headless and not json_mode:
            sys.stdout.write(CURSOR_SHOW + ALT_SCREEN_EXIT)
            sys.stdout.flush()
        session.stop()
