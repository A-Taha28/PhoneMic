"""Interactive Make/Join wizard and live terminal UI for `phonemic voicechat` / `phonemic vc`."""

from __future__ import annotations

import getpass
import json
import shutil
import sys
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
    _vu_bar,
    _wrap_help,
    fmt_duration,
)
from .vc_protocol import VoiceChatSnapshot, discover_rooms
from .voicechat import VoiceChatConfig, VoiceChatSession, default_nickname

ALT_SCREEN_ENTER = "\033[?1049h"
ALT_SCREEN_EXIT = "\033[?1049l"
CLEAR_SCREEN_HOME = "\033[H\033[2J"
CURSOR_HIDE = "\033[?25l"
CURSOR_SHOW = "\033[?25h"
BRIGHT_MAGENTA = "\033[95m"


def prompt_voicechat_setup(
    *,
    preset_mode: str | None = None,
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
) -> tuple[str, str, str, str, str]:
    """Prompt user cleanly for Mode -> Make/Join -> Room Name -> Password -> Nickname.

    Returns `(mode, role, room_name, password, nickname)`.
    """
    print_fn(_c(color, BOLD + BRIGHT_CYAN, "\nPhoneMic Voice Chat & Walkie-Talkie"))
    print_fn(_c(color, GRAY, "--------------------------------------------------"))

    # 1. Mode choice: Real-time Voice Chat vs Walkie-Talkie
    if preset_mode:
        mode = "walkie" if preset_mode.lower() in ("walkie", "walkie-talkie", "ptt") else "voicechat"
    else:
        print_fn("Choose communication mode:")
        print_fn(f"  {_c(color, BRIGHT_GREEN, '[1]')} Real-time Voice Chat  {_c(color, DIM, '(open mic, full-duplex)')}")
        print_fn(f"  {_c(color, BRIGHT_CYAN, '[2]')} Walkie-Talkie         {_c(color, DIM, '(press Space/T to talk & stop)')}")
        while True:
            ans = (input_fn("Select mode [1/2] (default 1): ") or "1").strip().lower()
            if ans in ("1", "vc", "voice", "voicechat", "chat"):
                mode = "voicechat"
                break
            if ans in ("2", "w", "wt", "walkie", "walkie-talkie", "ptt"):
                mode = "walkie"
                break
            print_fn("Please enter 1 for Voice Chat or 2 for Walkie-Talkie.")

    # 2. Room action: Make a room vs Join a room
    if preset_role:
        role = "host" if preset_role.lower() in ("host", "make", "create") else "client"
    else:
        print_fn("\nChoose room option:")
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

    # 3. Nickname (shared default from config or phone model)
    fallback_nick = (preset_nickname or saved_nickname or default_nickname()).strip()[:28]
    if preset_nickname:
        nickname = preset_nickname.strip()[:28]
    else:
        raw_nick = input_fn(f"\nYour nickname [{fallback_nick}]: ").strip()
        nickname = (raw_nick or fallback_nick)[:28]

    # 4. Room name & password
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

    return mode, role, room_name, password, nickname


def _vc_state_badge(snap: VoiceChatSnapshot, color: bool) -> str:
    if snap.state == "closed":
        return _c(color, BOLD + BRIGHT_RED, "■ ROOM CLOSED")
    if snap.muted:
        return _c(color, BOLD + BRIGHT_YELLOW, "◐ MIC MUTED")
    if snap.mode == "walkie":
        if snap.talking:
            return _c(color, BOLD + BRIGHT_GREEN, "🎙 TALKING (PTT)")
        return _c(color, BOLD + BRIGHT_CYAN, "🎧 LISTENING (PTT)")
    return _c(color, BOLD + BRIGHT_GREEN, "● OPEN MIC LIVE")


def _peer_status_badge(talking: bool, muted: bool, active_speaker: bool, color: bool) -> str:
    if muted:
        return _c(color, YELLOW, "🔇 MUTED")
    if active_speaker:
        return _c(color, BOLD + BRIGHT_GREEN, "🔊 ACTIVE")
    if talking:
        return _c(color, GREEN, "🎙 TALK  ")
    return _c(color, CYAN, "🎧 LISTEN")


def _build_room_lines(snap: VoiceChatSnapshot, inner_w: int, color: bool) -> list[str]:
    lock_tag = "🔒 Password" if snap.has_password else "🔓 Open"
    mode_tag = "WALKIE-TALKIE (PTT)" if snap.mode == "walkie" else "REAL-TIME VOICE CHAT"
    role_tag = "HOST" if snap.role == "host" else "CLIENT"

    active_txt = (
        _c(color, BOLD + BRIGHT_GREEN, f"🔊 ACTIVE SPEAKER: {snap.active_speaker_name}")
        if snap.active_speaker_name
        else _c(color, DIM, "◌ Channel quiet (no active speaker)")
    )

    meter_w = max(10, min(38, inner_w - 22))
    mic_bar = _vu_bar(snap.mic_level, snap.mic_peak_hold_db, meter_w, color)
    mic_ruler = _db_ruler(meter_w, color)

    if snap.deafened:
        spk_txt = _c(color, BRIGHT_RED, "MUTED (Deafened)")
    elif snap.speaker_auto_muted:
        spk_txt = _c(color, BRIGHT_YELLOW, "AUTO-MUTED while talking")
    else:
        spk_txt = _c(color, BRIGHT_GREEN, f"ON ({int(round(snap.speaker_volume * 100))}%)")

    lines = [
        f"Room    : {_c(color, BOLD + WHITE, '#' + snap.room_name)}  [{lock_tag}]  ({role_tag} @ {snap.host_ip}:{snap.port})",
        f"Mode    : {_c(color, BRIGHT_CYAN, mode_tag)}   Self: {_c(color, BOLD, snap.self_nickname)}",
        f"State   : {_vc_state_badge(snap, color)}   {active_txt}",
        f"Mic VU  : {mic_bar} {snap.mic_db:5.1f} dB",
        f"          {mic_ruler}",
        f"Levels  : Mic Gain {snap.gain_db:+5.1f} dB  |  Speaker: {spk_txt}",
        f"Audio   : Capture={snap.backend_name or '?'}  Output={snap.playback_name or '?'}",
    ]
    if snap.mode == "voicechat" and not snap.deafened:
        lines.append(_c(color, DIM, "Tip     : Use headphones in Open-Mic mode on Termux to avoid speaker echo."))
    return lines


def _build_peers_lines(snap: VoiceChatSnapshot, inner_w: int, color: bool) -> list[str]:
    if not snap.peers:
        return [_c(color, DIM, "Waiting for room roster...")]

    lines = []
    compact = inner_w < 68
    for p in snap.peers:
        badge = _peer_status_badge(p.talking, p.muted, p.active_speaker, color)
        name_part = p.nickname + (" (you)" if p.is_self else "")
        if p.is_host:
            name_part += " [HOST]"
        dev_part = f" · {p.device_model}" if p.device_model else ""
        mode_short = "PTT" if p.mode == "walkie" else "VC"
        lvl_txt = f"{p.level_db:5.1f}dB" if (p.talking and not p.muted) else "  --  "
        seen_txt = "local" if p.is_self else f"{p.last_seen_ago_ms / 1000.0:.1f}s"

        if compact:
            lines.append(f"{badge}  {_c(color, BOLD, name_part)}{_c(color, DIM, dev_part)}")
            lines.append(_c(color, GRAY, f"          {mode_short} | {p.ip} | seen {seen_txt} | lvl {lvl_txt}"))
        else:
            left = f"{badge}  {_c(color, BOLD, name_part)}{_c(color, DIM, dev_part)}"
            right = _c(color, GRAY, f"[{mode_short}] {p.ip:<15} seen:{seen_txt:<5} lvl:{lvl_txt}")
            lines.append(_pad_ansi(left, max(24, inner_w - 42)) + " " + right)
    return lines


def _build_vc_info_lines(snap: VoiceChatSnapshot, color: bool) -> list[str]:
    wl = _c(color, GREEN, "Active") if snap.wakelock_active else _c(color, GRAY, "Off")
    lines = [
        f"Stats   : TX {snap.packets_tx} pkts  |  RX {snap.packets_rx} pkts  |  Uptime {fmt_duration(snap.uptime_sec)}  |  WakeLock: {wl}",
        f"Status  : {snap.status_message}",
    ]
    if snap.events:
        lines.append(_c(color, BRIGHT_CYAN, "Recent Room Events:"))
        for ev in list(snap.events)[-4:]:
            lines.append(_c(color, GRAY, f"  • {ev}"))
    return lines


def render_vc_dashboard(snap: VoiceChatSnapshot, *, show_info: bool = True, width: int = 86, color: bool = True) -> str:
    w = max(36, min(120, int(width)))
    inner = w - 4

    header_raw = _c(color, BOLD + BRIGHT_CYAN, "PhoneMic Termux Voice Room") + _c(color, GRAY, f"  |  {len(snap.peers)} connected")
    header = _pad_ansi(header_raw, w)
    out: list[str] = [header]
    out.extend(_box_panel("Room & Audio", _build_room_lines(snap, inner, color), w, color, accent=BRIGHT_CYAN))
    out.extend(
        _box_panel(
            f"Connected Devices ({len(snap.peers)})",
            _build_peers_lines(snap, inner, color),
            w,
            color,
            accent=BRIGHT_GREEN,
        )
    )
    if show_info:
        out.extend(_box_panel("Session Info & Events", _build_vc_info_lines(snap, color), w, color, accent=BRIGHT_MAGENTA))

    talk_label = "[Space/T] Talk/Stop" if snap.mode == "walkie" else "[Space/M] Mute Mic"
    controls = [
        talk_label,
        "[O] Speaker",
        "[B] Switch Mode",
        "[+/-] Mic Gain",
        "[ / ] Vol",
        "[I] Info",
        "[Q] Leave",
    ]
    out.extend(_wrap_help(controls, w, color))
    return "\n".join(out)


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
                            f"[{snap.mode.upper()}] #{snap.room_name} ({len(snap.peers)} peers: {peers_str}) "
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
            force_draw = True
            while not session._stop_event.is_set():
                ch = keys.poll_key(timeout=0.08)
                if ch:
                    lo = ch.lower()
                    if ch in ("\x03", "\x04") or lo == "q":
                        break
                    elif ch == " " or lo == "t":
                        session.toggle_talk()
                    elif lo == "m":
                        session.toggle_mute()
                    elif lo == "o":
                        session.toggle_deafen()
                    elif lo == "b":
                        session.switch_mode()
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

                now = time.monotonic()
                if now - last_draw >= 0.12:
                    cols = shutil.get_terminal_size((86, 26)).columns
                    snap = session.snapshot()
                    frame = render_vc_dashboard(snap, show_info=show_info, width=cols, color=color)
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
