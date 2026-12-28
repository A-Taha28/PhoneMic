"""Voice Chat Studio page for Windows & Linux PC Receiver."""
import tkinter as tk

from . import settings_meta as sm, system
from .const import DEFAULT_VC_PORT
from .gui import Page, fmt_time
from .pages import ResponsiveColumns, label
from .voicechat import normalize_platform_id, platform_label
from .widgets import (
    T,
    Card,
    Combo,
    FlatButton,
    LevelMeter,
    PillBadge,
    Segmented,
    Slider,
    SurfaceBox,
    TextInput,
    Toggle,
    autowrap,
    bg_of,
    dp,
    font,
)

GAP = 12


def _platform_badge_style(platform_id):
    pid = normalize_platform_id(platform_id)
    return {
        "android": ("Android", T.GOOD),
        "linux": ("Linux", T.ACCENT_HI),
        "windows": ("Windows", T.BLUE_HI),
        "termux": ("Termux", T.WARN),
    }.get(pid, ("Device", T.MUTED))


class VoiceChatPage(Page):
    """Full-duplex LAN Voice Chat room lobby & live 3-section room controls."""

    def build(self):
        app = self.app
        vc = app.vc
        snap = vc.snapshot()
        saved = app._vc_form_state
        vc_cfg = app.cfg.data.get("voicechat", {})

        self._view_mode = None  # "lobby" | "room"
        self._was_in_room = snap.in_room
        self._user_leaving = False
        self._last_lobby_state_sig = None
        self._last_scan_note = None
        self._last_rooms_sig = None
        self._last_rooms_struct_sig = None
        self._last_peers_sig = None
        self._last_peers_struct_sig = None
        self._last_room_bar_sig = None
        self._last_room_timer_sig = None
        self._last_room_vis_mode = None
        self._last_peers_header_sig = None
        self._last_ctrl_sig = None
        self._room_row_widgets = []
        self._room_rows = {}
        self._peer_row_widgets = {}
        self._peer_rows = {}
        self._mic_dev_map = {}
        self._spk_dev_map = {}

        self.var_nick = tk.StringVar(value=saved.get("nick", snap.nickname))
        self.var_mode = saved.get("mode", "join")
        self.var_join_name = tk.StringVar(value=saved.get("join_name", ""))
        self.var_join_pw = tk.StringVar(value=saved.get("join_pw", ""))
        self.var_make_name = tk.StringVar(value=saved.get("make_name", vc_cfg.get("room_name", "room-1") or "room-1"))
        self.var_make_pw = tk.StringVar(value=saved.get("make_pw", ""))
        self.var_make_vis = bool(saved.get("make_vis", vc_cfg.get("visible", True)))
        self.var_host_ip = tk.StringVar(value=saved.get("host_ip", ""))
        self.var_port = tk.StringVar(value=saved.get("port", str(vc_cfg.get("port", DEFAULT_VC_PORT))))

        for var, key in (
            (self.var_nick, "nick"),
            (self.var_join_name, "join_name"),
            (self.var_join_pw, "join_pw"),
            (self.var_make_name, "make_name"),
            (self.var_make_pw, "make_pw"),
            (self.var_host_ip, "host_ip"),
            (self.var_port, "port"),
        ):
            var.trace_add("write", lambda *_a, v=var, k=key: app._vc_form_state.__setitem__(k, v.get()))

        # ---- Lobby container -------------------------------------------------
        self.lobby_wrap = tk.Frame(self.body, bg=T.BG)
        self._build_lobby(self.lobby_wrap)

        # ---- Active room 3-section container ---------------------------------
        self.room_wrap = tk.Frame(self.body, bg=T.BG)
        self._build_active_room(self.room_wrap)

        self._sync_devices()
        self.refresh_slow()

    # ==========================================================================
    # LOBBY VIEW (Identity + Create/Join + Nearby Visible Rooms + Audio Setup)
    # ==========================================================================
    def _build_lobby(self, parent):
        gap = dp(GAP)
        # Compact identity + audio device bar at top of lobby
        id_card = Card(parent, pad=12)
        id_card.pack(fill="x", pady=(0, gap))
        top_row = tk.Frame(id_card.body, bg=T.SURFACE)
        top_row.pack(fill="x")
        top_row.grid_columnconfigure(1, weight=1)

        plat_lbl, plat_col = _platform_badge_style(self.app.vc.snapshot().platform)
        PillBadge(top_row, f"This PC: {plat_lbl}", fg=plat_col, bg=T.SURFACE2, border=T.BORDER, size=9, corner=7).grid(
            row=0, column=0, sticky="w", padx=(0, dp(10))
        )
        nick_box = tk.Frame(top_row, bg=T.SURFACE)
        nick_box.grid(row=0, column=1, sticky="w")
        label(nick_box, "Display Name", fg=T.MUTED, size=9, bg=T.SURFACE).pack(side="left", padx=(0, dp(6)))
        TextInput(nick_box, textvariable=self.var_nick, width=18, placeholder="Nickname", size=9).pack(
            side="left", padx=(0, dp(6))
        )
        FlatButton(nick_box, "Apply", self._apply_nick, style="normal", size=9, padx=10, pady=4).pack(side="left")

        self.lobby_status_badge = PillBadge(top_row, "LAN Ready", fg=T.MUTED, bg=T.SURFACE2, border=T.BORDER, size=9, corner=7)
        self.lobby_status_badge.grid(row=0, column=2, sticky="e")

        # 2-column responsive main split
        cols = ResponsiveColumns(parent, breakpoint=660)
        cols.pack(fill="both", expand=True)
        left, right = cols.left, cols.right

        # ---- Left Column: Join / Make Room Card ----
        setup = Card(left, "Room Setup", pad=16)
        setup.pack(fill="x", pady=(0, gap))

        self.mode_seg = Segmented(
            setup.body,
            [("join", "Join Room"), ("make", "Make Room")],
            self.var_mode,
            self._pick_lobby_mode,
            bg=T.SURFACE,
        )
        self.mode_seg.pack(fill="x", pady=(0, dp(12)))

        # Join form frame
        self.join_frame = tk.Frame(setup.body, bg=T.SURFACE)
        self._form_field(self.join_frame, "Room name", self.var_join_name, placeholder="e.g. studio-chat")
        self._form_field(self.join_frame, "Password (if required)", self.var_join_pw, placeholder="Leave blank if open", show="*")

        host_row = tk.Frame(self.join_frame, bg=T.SURFACE)
        host_row.pack(fill="x", pady=(dp(4), dp(8)))
        host_row.grid_columnconfigure(0, weight=2)
        host_row.grid_columnconfigure(1, weight=1)
        f_ip = tk.Frame(host_row, bg=T.SURFACE)
        f_ip.grid(row=0, column=0, sticky="ew", padx=(0, dp(8)))
        label(f_ip, "Direct Host IP (optional)", fg=T.MUTED, size=9, bg=T.SURFACE).pack(anchor="w", pady=(0, dp(3)))
        TextInput(f_ip, textvariable=self.var_host_ip, width=18, placeholder="Auto LAN", size=9).pack(fill="x")
        f_pt = tk.Frame(host_row, bg=T.SURFACE)
        f_pt.grid(row=0, column=1, sticky="ew")
        label(f_pt, "UDP Port", fg=T.MUTED, size=9, bg=T.SURFACE).pack(anchor="w", pady=(0, dp(3)))
        TextInput(f_pt, textvariable=self.var_port, width=8, placeholder="5002", size=9).pack(fill="x")

        self.btn_join_room = FlatButton(self.join_frame, "Join Room", self._submit_join, style="primary", size=10, pady=7)
        self.btn_join_room.pack(fill="x", pady=(dp(4), 0))

        # Make form frame
        self.make_frame = tk.Frame(setup.body, bg=T.SURFACE)
        self._form_field(self.make_frame, "Room name", self.var_make_name, placeholder="e.g. room-1")
        self._form_field(self.make_frame, "Password (optional)", self.var_make_pw, placeholder="No password = open tap-to-join", show="*")

        vis_box = SurfaceBox(self.make_frame, bg=T.SURFACE2, border=T.BORDER, corner=8)
        vis_box.pack(fill="x", pady=(dp(4), dp(8)))
        vis_in = tk.Frame(vis_box, bg=T.SURFACE2)
        vis_in.pack(fill="x", padx=dp(10), pady=dp(8))
        vis_txt = tk.Frame(vis_in, bg=T.SURFACE2)
        vis_txt.pack(side="left", fill="x", expand=True)
        label(vis_txt, "Visible to nearby devices", size=10, weight="bold", bg=T.SURFACE2).pack(anchor="w")
        label(vis_txt, "Turn off to hide room from LAN discovery scans.", fg=T.DIM, size=8, bg=T.SURFACE2).pack(anchor="w")
        self.make_vis_toggle = Toggle(vis_in, self.var_make_vis, self._toggle_make_vis, bg=T.SURFACE2)
        self.make_vis_toggle.pack(side="right", padx=(dp(8), 0))

        mk_port_row = tk.Frame(self.make_frame, bg=T.SURFACE)
        mk_port_row.pack(fill="x", pady=(0, dp(8)))
        label(mk_port_row, "Host UDP Port", fg=T.MUTED, size=9, bg=T.SURFACE).pack(side="left", padx=(0, dp(10)))
        TextInput(mk_port_row, textvariable=self.var_port, width=9, placeholder="5002", size=9).pack(side="left")

        self.btn_make_room = FlatButton(self.make_frame, "Create Room", self._submit_make, style="primary", size=10, pady=7)
        self.btn_make_room.pack(fill="x", pady=(dp(4), 0))

        self.lobby_error_lbl = autowrap(
            tk.Label(setup.body, text="", bg=T.SURFACE, fg=T.BAD, font=font(9), anchor="w", justify="left", wraplength=dp(260))
        )
        self._apply_lobby_mode_widgets()

        # Audio devices card below setup on left
        dev_card = Card(left, "Voice Chat Audio Devices", pad=14)
        dev_card.pack(fill="x")
        label(dev_card.body, "Microphone input", fg=T.MUTED, size=9, bg=T.SURFACE).pack(anchor="w", pady=(0, dp(3)))
        self.lobby_mic_combo = Combo(dev_card.body, [], width=30, command=self._pick_mic_dev)
        self.lobby_mic_combo.pack(fill="x", pady=(0, dp(8)))
        label(dev_card.body, "Speaker / headphone output", fg=T.MUTED, size=9, bg=T.SURFACE).pack(anchor="w", pady=(0, dp(3)))
        self.lobby_spk_combo = Combo(dev_card.body, [], width=30, command=self._pick_spk_dev)
        self.lobby_spk_combo.pack(fill="x")

        # ---- Right Column: Nearby Visible Rooms Card ----
        nearby = Card(right, "Nearby Visible Rooms", pad=16)
        nearby.pack(fill="x")
        bar = tk.Frame(nearby.body, bg=T.SURFACE)
        bar.pack(fill="x", pady=(0, dp(8)))
        self.btn_scan_rooms = FlatButton(bar, "Scan LAN", self._scan_rooms, style="blue", size=9, padx=12, pady=5)
        self.btn_scan_rooms.pack(side="left")
        self.scan_note_lbl = label(bar, "Scan Wi-Fi & USB for visible rooms.", fg=T.DIM, size=9, bg=T.SURFACE)
        self.scan_note_lbl.pack(side="left", padx=(dp(10), 0))

        self.rooms_list_box = tk.Frame(nearby.body, bg=T.SURFACE)
        self.rooms_list_box.pack(fill="x")

    def _form_field(self, parent, title_txt, var, placeholder="", show=""):
        label(parent, title_txt, fg=T.MUTED, size=9, bg=T.SURFACE).pack(anchor="w", pady=(0, dp(3)))
        e = TextInput(parent, textvariable=var, width=26, placeholder=placeholder, size=10, show=show)
        e.pack(fill="x", pady=(0, dp(8)))
        return e

    def _pick_lobby_mode(self, mode):
        if mode != self.var_mode:
            self.app.vc.clear_error()
            self.lobby_error_lbl.configure(text="")
        self.var_mode = mode
        self.app._vc_form_state["mode"] = mode
        self._apply_lobby_mode_widgets()

    def _apply_lobby_mode_widgets(self):
        self.join_frame.pack_forget()
        self.make_frame.pack_forget()
        self.lobby_error_lbl.pack_forget()
        if self.var_mode == "make":
            self.make_frame.pack(fill="x")
        else:
            self.join_frame.pack(fill="x")
        if self.lobby_error_lbl.cget("text"):
            self.lobby_error_lbl.pack(fill="x", pady=(dp(8), 0))

    # ==========================================================================
    # ACTIVE ROOM VIEW (3 Clean Sections matching Mobile Layout)
    # ==========================================================================
    def _build_active_room(self, parent):
        gap = dp(GAP)
        # ---- SECTION 1: Compact Top Room Info Bar ----
        top_card = Card(parent, pad=12, accent_border=T.BORDER_HI)
        top_card.pack(fill="x", pady=(0, gap))

        line1 = tk.Frame(top_card.body, bg=T.SURFACE)
        line1.pack(fill="x")
        self.room_dot = tk.Label(line1, text="\u25cf", bg=T.SURFACE, fg=T.GOOD, font=font(10))
        self.room_dot.pack(side="left", padx=(0, dp(6)))
        self.room_title_lbl = tk.Label(
            line1, text="Room", fg=T.TEXT, bg=T.SURFACE, font=font(14, "bold", display=True)
        )
        self.room_title_lbl.pack(side="left", padx=(0, dp(8)))
        self.room_role_badge = PillBadge(line1, "HOST", fg=T.ACCENT_HI, bg=T.SURFACE2, border=T.BORDER, size=8, corner=6)
        self.room_role_badge.pack(side="left", padx=(0, dp(6)))
        self.room_lock_badge = PillBadge(line1, "Open", fg=T.GOOD, bg=T.SURFACE2, border=T.BORDER, size=8, corner=6)
        self.room_lock_badge.pack(side="left")

        right_meta = tk.Frame(line1, bg=T.SURFACE)
        right_meta.pack(side="right")
        self.room_timer_lbl = tk.Label(right_meta, text="00:00", bg=T.SURFACE, fg=T.ACCENT_HI, font=font(12, "bold", True))
        self.room_timer_lbl.pack(side="right")
        self.room_self_badge = PillBadge(right_meta, "", fg=T.TEXT, bg=T.SURFACE2, border=T.BORDER, size=8, corner=6)
        self.room_self_badge.pack(side="right", padx=(0, dp(8)))

        line2 = tk.Frame(top_card.body, bg=T.SURFACE)
        line2.pack(fill="x", pady=(dp(6), 0))
        self.room_addr_lbl = label(line2, "", fg=T.MUTED, size=9, bg=T.SURFACE)
        self.room_addr_lbl.pack(side="left")

        self.room_vis_wrap = tk.Frame(line2, bg=T.SURFACE)
        self.room_vis_wrap.pack(side="right")
        label(self.room_vis_wrap, "Visible", fg=T.MUTED, size=9, bg=T.SURFACE).pack(side="left", padx=(0, dp(6)))
        self.room_vis_toggle = Toggle(self.room_vis_wrap, True, self._toggle_active_vis, bg=T.SURFACE)
        self.room_vis_toggle.pack(side="left")
        self.room_vis_badge = PillBadge(line2, "Visible", fg=T.ACCENT_HI, bg=T.SURFACE2, border=T.BORDER, size=8, corner=6)
        self.btn_room_qr = FlatButton(line2, "Share QR", self._show_invite_qr, style="normal", size=8, padx=9, pady=3)
        self.btn_room_qr.pack(side="right", padx=(0, dp(8)))

        # ---- SECTION 2 & 3 Split Responsively ----
        cols = ResponsiveColumns(parent, breakpoint=660)
        cols.pack(fill="both", expand=True)
        left, right = cols.left, cols.right

        # ---- SECTION 2: Voice Controls Card ----
        ctrl = Card(left, "Voice Controls", pad=14)
        ctrl.pack(fill="x")

        btn_pair = tk.Frame(ctrl.body, bg=T.SURFACE)
        btn_pair.pack(fill="x", pady=(0, dp(10)))
        btn_pair.grid_columnconfigure(0, weight=1)
        btn_pair.grid_columnconfigure(1, weight=1)
        self.btn_room_mute = FlatButton(btn_pair, "Mute Mic", self._toggle_mute, style="normal", size=10, pady=7)
        self.btn_room_mute.grid(row=0, column=0, sticky="ew", padx=(0, dp(6)))
        self.btn_room_deafen = FlatButton(btn_pair, "Mute Spk", self._toggle_deafen, style="normal", size=10, pady=7)
        self.btn_room_deafen.grid(row=0, column=1, sticky="ew", padx=(dp(6), 0))

        self.mic_meter = LevelMeter(ctrl.body, height=34, bg=T.SURFACE)
        self.mic_meter.pack(fill="x", pady=(0, dp(8)))

        gain_hdr = tk.Frame(ctrl.body, bg=T.SURFACE)
        gain_hdr.pack(fill="x")
        label(gain_hdr, "Mic Gain", fg=T.MUTED, size=9, bg=T.SURFACE).pack(side="left")
        self.room_gain_lbl = label(gain_hdr, "100%", fg=T.ACCENT_HI, size=9, weight="bold", bg=T.SURFACE)
        self.room_gain_lbl.pack(side="right")
        self.room_gain_slider = Slider(
            ctrl.body,
            0.25,
            3.0,
            self.app.vc.snapshot().mic_gain,
            0.05,
            default=1.0,
            command=self._set_mic_gain,
            bg=T.SURFACE,
        )
        self.room_gain_slider.pack(fill="x", pady=(dp(2), dp(10)))

        label(ctrl.body, "Microphone input", fg=T.MUTED, size=8, bg=T.SURFACE).pack(anchor="w", pady=(0, dp(2)))
        self.room_mic_combo = Combo(ctrl.body, [], width=26, command=self._pick_mic_dev)
        self.room_mic_combo.pack(fill="x", pady=(0, dp(8)))
        label(ctrl.body, "Speaker output", fg=T.MUTED, size=8, bg=T.SURFACE).pack(anchor="w", pady=(0, dp(2)))
        self.room_spk_combo = Combo(ctrl.body, [], width=26, command=self._pick_spk_dev)
        self.room_spk_combo.pack(fill="x", pady=(0, dp(12)))

        self.btn_room_leave = FlatButton(ctrl.body, "Leave Room", self._leave_room, style="danger", size=10, pady=7)
        self.btn_room_leave.pack(fill="x")

        # ---- SECTION 3: Connected Devices Card ----
        peers_card = Card(right, "Connected Devices", pad=14)
        peers_card.pack(fill="x")
        p_hdr = tk.Frame(peers_card.body, bg=T.SURFACE)
        p_hdr.pack(fill="x", pady=(0, dp(8)))
        self.peers_count_lbl = label(p_hdr, "0 devices online", fg=T.MUTED, size=9, bg=T.SURFACE)
        self.peers_count_lbl.pack(side="left")
        self.active_spk_badge = PillBadge(p_hdr, "Idle", fg=T.DIM, bg=T.SURFACE2, border=T.BORDER, size=8, corner=6)
        self.active_spk_badge.pack(side="right")

        self.peers_list_box = tk.Frame(peers_card.body, bg=T.SURFACE)
        self.peers_list_box.pack(fill="x")

    # ==========================================================================
    # ACTIONS
    # ==========================================================================
    def _sync_devices(self):
        vc = self.app.vc
        mics = vc.list_mic_devices()
        spks = vc.list_speaker_devices()
        self._mic_dev_map = {d.name: d for d in mics}
        self._spk_dev_map = {d.name: d for d in spks}
        cur_mic, cur_spk = vc.current_devices()
        mic_names = list(self._mic_dev_map.keys())
        spk_names = list(self._spk_dev_map.keys())
        cur_mic_name = cur_mic.name if cur_mic else ""
        cur_spk_name = cur_spk.name if cur_spk else ""
        self.lobby_mic_combo.set_values(mic_names, cur_mic_name)
        self.room_mic_combo.set_values(mic_names, cur_mic_name)
        self.lobby_spk_combo.set_values(spk_names, cur_spk_name)
        self.room_spk_combo.set_values(spk_names, cur_spk_name)

    def _pick_mic_dev(self, name):
        self.app.vc.set_devices(mic_name=name)
        self.lobby_mic_combo.set(name)
        self.room_mic_combo.set(name)

    def _pick_spk_dev(self, name):
        self.app.vc.set_devices(speaker_name=name)
        self.lobby_spk_combo.set(name)
        self.room_spk_combo.set(name)

    def _apply_nick(self):
        self.app.vc.set_nickname(self.var_nick.get())
        self.var_nick.set(self.app.vc.snapshot().nickname)
        self.app.notify(f"Display name set to {self.var_nick.get()}.", "good", 2500)

    def _toggle_make_vis(self, flag):
        self.var_make_vis = bool(flag)
        self.app._vc_form_state["make_vis"] = self.var_make_vis

    def _toggle_active_vis(self, flag):
        self.app.vc.set_room_visible(bool(flag))

    def _submit_make(self):
        self.app.vc.set_nickname(self.var_nick.get())
        port = self._parse_port(self.var_port.get())
        if port is None:
            self._show_lobby_error("UDP port must be between 1 and 65535.")
            return
        ok, msg = self.app.vc.create_room(
            room_name=self.var_make_name.get(),
            password=self.var_make_pw.get(),
            visible=self.var_make_vis,
            port=port,
        )
        if ok:
            self._show_lobby_error("")
            self.app.notify(msg, "good", 3500)
        else:
            self._show_lobby_error(msg)
        self.refresh_slow()

    def _submit_join(self):
        self.app.vc.set_nickname(self.var_nick.get())
        name = self.var_join_name.get().strip()
        if not name:
            self._show_lobby_error("Please enter the room name to join.")
            return
        port = self._parse_port(self.var_port.get())
        if port is None:
            self._show_lobby_error("UDP port must be between 1 and 65535.")
            return
        self._show_lobby_error("")
        self.app.vc.join_room_async(
            room_name=name,
            password=self.var_join_pw.get(),
            explicit_host=self.var_host_ip.get().strip(),
            port=port,
        )
        self.refresh_slow()

    def _scan_rooms(self):
        port = self._parse_port(self.var_port.get()) or DEFAULT_VC_PORT
        self.app.vc.scan_rooms_async(port=port, explicit_host=self.var_host_ip.get().strip())
        self.refresh_slow()

    def _click_discovered_room(self, room):
        self.app.vc.set_nickname(self.var_nick.get())
        pw = ""
        if room.has_password:
            pw = self.app.ask_password(
                "Enter Room Password",
                f"Enter password for '{room.room_name}':",
            )
            if pw is None:
                return
        self.app.vc.join_room_async(
            room_name=room.room_name,
            password=pw,
            explicit_host=room.host_ip,
            port=room.port,
            target_room=room,
        )
        self.refresh_slow()

    def _toggle_mute(self):
        self.app.vc.toggle_mute()
        self.refresh_slow()

    def _toggle_deafen(self):
        self.app.vc.toggle_deafen()
        self.refresh_slow()

    def _set_mic_gain(self, gain):
        self.app.vc.set_mic_gain(gain)
        self.room_gain_lbl.configure(text=f"{int(round(float(gain) * 100))}%")

    def _leave_room(self):
        self._user_leaving = True
        self.app.vc.leave_room()
        self.refresh_slow()

    def _parse_port(self, raw):
        clean = str(raw or "").strip()
        if not clean:
            return DEFAULT_VC_PORT
        try:
            v = int(clean)
            return v if 1 <= v <= 65535 else None
        except ValueError:
            return None

    def _show_lobby_error(self, msg):
        txt = str(msg or "").strip()
        self.lobby_error_lbl.configure(text=txt)
        self._apply_lobby_mode_widgets()

    # ==========================================================================
    # PERIODIC REFRESH
    # ==========================================================================
    def on_show(self):
        self._sync_devices()
        self._last_lobby_state_sig = None
        self._last_scan_note = None
        self._last_rooms_sig = None
        self._last_peers_sig = None
        self._last_room_bar_sig = None
        self._last_room_timer_sig = None
        self._last_peers_header_sig = None
        self._last_ctrl_sig = None
        self.refresh_slow()

    def refresh_fast(self):
        in_room, muted, mic_db = self.app.vc.mic_meter_state()
        if in_room:
            db = -60.0 if muted else mic_db
            self.mic_meter.update_levels(db, db, db, False)

    def refresh_slow(self):
        snap = self.app.vc.snapshot()
        want_view = "room" if snap.in_room else "lobby"
        if self._was_in_room and not snap.in_room:
            notice = str(snap.status_text or "").strip()
            if not self._user_leaving and notice:
                self.app.notify(notice, "warn", 5000)
                self._show_lobby_error(notice)
            self._user_leaving = False
            self._last_room_vis_mode = None
            self._last_room_bar_sig = None
            self._last_room_timer_sig = None
            self._last_peers_header_sig = None
            self._last_ctrl_sig = None
        elif snap.in_room:
            self._user_leaving = False
        self._was_in_room = snap.in_room

        if want_view != self._view_mode:
            self._view_mode = want_view
            self.lobby_wrap.pack_forget()
            self.room_wrap.pack_forget()
            if want_view == "room":
                self.room_wrap.pack(fill="both", expand=True)
            else:
                self.lobby_wrap.pack(fill="both", expand=True)

        if not snap.in_room:
            self._refresh_lobby_slow(snap)
        else:
            self._refresh_room_slow(snap)

    def _refresh_lobby_slow(self, snap):
        state_sig = (snap.connecting, snap.scanning)
        if state_sig != self._last_lobby_state_sig:
            self._last_lobby_state_sig = state_sig
            if snap.connecting:
                self.lobby_status_badge.set_badge("Connecting...", fg=T.ACCENT_HI)
            elif snap.scanning:
                self.lobby_status_badge.set_badge("Scanning...", fg=T.BLUE_HI)
            else:
                self.lobby_status_badge.set_badge("LAN Ready", fg=T.MUTED)

            self.btn_scan_rooms.set_enabled(not snap.scanning and not snap.connecting)
            self.btn_scan_rooms.set_text("Scanning..." if snap.scanning else "Scan LAN")
            self.btn_join_room.set_enabled(not snap.connecting)
            self.btn_make_room.set_enabled(not snap.connecting)

        if snap.scan_status and snap.scan_status != self._last_scan_note:
            self._last_scan_note = snap.scan_status
            self.scan_note_lbl.configure(text=snap.scan_status)
        if snap.error_text and snap.error_text != self.lobby_error_lbl.cget("text"):
            self._show_lobby_error(snap.error_text)

        sig = tuple(
            (r.host_ip, r.port, r.room_id, r.room_name, r.has_password, r.host_name, r.host_platform, r.peer_count, r.rtt_ms)
            for r in snap.nearby_rooms
        )
        if sig != self._last_rooms_sig:
            self._last_rooms_sig = sig
            self._sync_rooms_list(snap.nearby_rooms)

    def _sync_rooms_list(self, rooms):
        if not rooms:
            if self._last_rooms_struct_sig == ():
                return
            for w in self._room_row_widgets:
                w.destroy()
            self._room_row_widgets.clear()
            self._room_rows.clear()
            self._last_rooms_struct_sig = ()
            empty = SurfaceBox(self.rooms_list_box, bg=T.SURFACE2, border=T.BORDER, corner=8)
            empty.pack(fill="x", pady=dp(4))
            autowrap(
                tk.Label(
                    empty,
                    text="No visible rooms found yet.\nTap Scan LAN, or enter a hidden room's exact name to join.",
                    bg=T.SURFACE2,
                    fg=T.MUTED,
                    font=font(9),
                    justify="center",
                    padx=dp(12),
                    pady=dp(18),
                )
            ).pack(fill="x")
            self._room_row_widgets.append(empty)
            return

        struct_sig = tuple((r.host_ip, r.port, r.room_id, r.has_password, r.host_platform) for r in rooms)
        if struct_sig == self._last_rooms_struct_sig:
            for room in rooms:
                key = (room.host_ip, room.port, room.room_id)
                row_ui = self._room_rows.get(key)
                if row_ui is None:
                    continue
                row_ui["room_ref"][0] = room
                if row_ui["room_name"] != room.room_name:
                    row_ui["room_name"] = room.room_name
                    row_ui["title_lbl"].configure(text=room.room_name)
                meta = f"{room.host_name}  •  {room.host_ip}:{room.port}  •  {room.peer_count} online  •  {room.rtt_ms}ms"
                if row_ui["meta"] != meta:
                    row_ui["meta"] = meta
                    row_ui["meta_lbl"].configure(text=meta)
            return

        for w in self._room_row_widgets:
            w.destroy()
        self._room_row_widgets.clear()
        self._room_rows.clear()
        self._last_rooms_struct_sig = struct_sig

        for room in rooms:
            box = SurfaceBox(self.rooms_list_box, bg=T.SURFACE2, border=T.BORDER, corner=8)
            box.pack(fill="x", pady=(0, dp(8)))
            row = tk.Frame(box, bg=T.SURFACE2)
            row.pack(fill="x", padx=dp(10), pady=dp(8))

            left = tk.Frame(row, bg=T.SURFACE2)
            left.pack(side="left", fill="x", expand=True)
            title_row = tk.Frame(left, bg=T.SURFACE2)
            title_row.pack(fill="x")
            title_lbl = label(title_row, room.room_name, size=11, weight="bold", bg=T.SURFACE2)
            title_lbl.pack(side="left", padx=(0, dp(6)))
            lock_txt = "Locked" if room.has_password else "Open"
            lock_col = T.WARN if room.has_password else T.GOOD
            PillBadge(title_row, lock_txt, fg=lock_col, bg=T.SURFACE, border=T.BORDER, size=8, corner=6).pack(
                side="left", padx=(0, dp(6))
            )
            p_lbl, p_col = _platform_badge_style(room.host_platform)
            PillBadge(title_row, p_lbl, fg=p_col, bg=T.SURFACE, border=T.BORDER, size=8, corner=6).pack(side="left")

            meta = f"{room.host_name}  •  {room.host_ip}:{room.port}  •  {room.peer_count} online  •  {room.rtt_ms}ms"
            meta_lbl = label(left, meta, fg=T.MUTED, size=8, bg=T.SURFACE2)
            meta_lbl.pack(anchor="w", pady=(dp(3), 0))

            room_ref = [room]
            FlatButton(
                row,
                "Unlock" if room.has_password else "Join",
                lambda ref=room_ref: self._click_discovered_room(ref[0]),
                style="primary" if not room.has_password else "warn",
                size=9,
                padx=12,
                pady=5,
            ).pack(side="right", padx=(dp(8), 0))
            self._room_row_widgets.append(box)
            self._room_rows[(room.host_ip, room.port, room.room_id)] = {
                "card": box,
                "title_lbl": title_lbl,
                "meta_lbl": meta_lbl,
                "room_ref": room_ref,
                "room_name": room.room_name,
                "meta": meta,
            }

    def _refresh_room_slow(self, snap):
        is_host = snap.role == "host"
        bar_sig = (
            snap.room_name,
            snap.role,
            snap.has_password,
            snap.visible,
            snap.host_ip,
            snap.port,
            snap.nickname,
            snap.platform,
            len(snap.peers),
        )
        if bar_sig != self._last_room_bar_sig:
            self._last_room_bar_sig = bar_sig
            self.room_title_lbl.configure(text=snap.room_name)
            self.room_role_badge.set_badge("HOST" if is_host else "CLIENT", fg=T.ACCENT_HI if is_host else T.GOOD)
            self.room_lock_badge.set_badge(
                "Password" if snap.has_password else "Open",
                fg=T.WARN if snap.has_password else T.GOOD,
            )
            self.room_self_badge.set_badge(f"{snap.nickname} ({platform_label(snap.platform)})", fg=T.TEXT)
            self.room_addr_lbl.configure(text=f"{snap.host_ip}:{snap.port}  •  {len(snap.peers)} online")
            if is_host:
                if self._last_room_vis_mode != "host":
                    self._last_room_vis_mode = "host"
                    self.room_vis_badge.pack_forget()
                    self.room_vis_wrap.pack(side="right")
                if self.room_vis_toggle.get() != snap.visible:
                    self.room_vis_toggle.set(snap.visible, notify=False)
            else:
                if self._last_room_vis_mode != "client":
                    self._last_room_vis_mode = "client"
                    self.room_vis_wrap.pack_forget()
                    self.room_vis_badge.pack(side="right")
                self.room_vis_badge.set_badge(
                    "Visible" if snap.visible else "Hidden",
                    fg=T.ACCENT_HI if snap.visible else T.MUTED,
                )

        if snap.elapsed_seconds != self._last_room_timer_sig:
            self._last_room_timer_sig = snap.elapsed_seconds
            self.room_timer_lbl.configure(text=fmt_time(snap.elapsed_seconds))

        ctrl_sig = (snap.muted, snap.deafened, is_host, round(snap.mic_gain, 2))
        if ctrl_sig != self._last_ctrl_sig:
            self._last_ctrl_sig = ctrl_sig
            self.btn_room_mute.set_text("Unmute Mic" if snap.muted else "Mute Mic")
            self.btn_room_mute.set_style("warn" if snap.muted else "normal")
            self.btn_room_deafen.set_text("Unmute Spk" if snap.deafened else "Mute Spk")
            self.btn_room_deafen.set_style("danger" if snap.deafened else "normal")
            self.btn_room_leave.set_text("Close Room" if is_host else "Leave Room")
            self.room_gain_lbl.configure(text=f"{int(round(snap.mic_gain * 100))}%")
            if not getattr(self.room_gain_slider, "_dragging", False) and abs(self.room_gain_slider.get() - snap.mic_gain) > 0.02:
                self.room_gain_slider.set(snap.mic_gain)

        peers_hdr_sig = (len(snap.peers), snap.active_speaker_name)
        if peers_hdr_sig != self._last_peers_header_sig:
            self._last_peers_header_sig = peers_hdr_sig
            self.peers_count_lbl.configure(text=f"{len(snap.peers)} device{'s' if len(snap.peers) != 1 else ''} online")
            if snap.active_speaker_name:
                self.active_spk_badge.set_badge(f"Active: {snap.active_speaker_name}", fg=T.GOOD)
            else:
                self.active_spk_badge.set_badge("Quiet", fg=T.DIM)

        peers_sig = tuple(
            (
                p.peer_id,
                p.nickname,
                p.device_model,
                p.platform,
                p.ip,
                p.is_host,
                p.is_self,
                p.muted,
                p.active_speaker,
                p.locally_muted,
                round(p.local_volume, 2),
                is_host,
            )
            for p in snap.peers
        )
        if peers_sig != self._last_peers_sig:
            self._last_peers_sig = peers_sig
            self._sync_peers_list(snap.peers, is_host=is_host)

    @staticmethod
    def _peer_dev_text(peer):
        dev_txt = peer.device_model or platform_label(peer.platform)
        if peer.ip:
            dev_txt = f"{dev_txt}  •  {peer.ip}"
        return dev_txt

    def _apply_peer_row_state(self, row_ui, peer):
        is_muted = peer.muted or peer.locally_muted
        border_col = T.GOOD if (peer.active_speaker and not is_muted) else T.BORDER
        row_ui["card"].set_border(border_col)

        if row_ui["nickname"] != peer.nickname:
            row_ui["nickname"] = peer.nickname
            row_ui["name_lbl"].configure(text=peer.nickname)

        p_lbl, p_col = _platform_badge_style(peer.platform)
        row_ui["plat_badge"].set_badge(p_lbl, fg=p_col)

        dev_txt = self._peer_dev_text(peer)
        if row_ui["dev_txt"] != dev_txt:
            row_ui["dev_txt"] = dev_txt
            row_ui["dev_lbl"].configure(text=dev_txt)

        if peer.is_self:
            st_txt = "MUTED" if peer.muted else ("ACTIVE" if peer.active_speaker else "LIVE")
            st_col = T.WARN if peer.muted else (T.GOOD if peer.active_speaker else T.ACCENT_HI)
            row_ui["self_badge"].set_badge(st_txt, fg=st_col)
        else:
            row_ui["mute_btn"].set_text("Unmute" if peer.locally_muted else "Mute")
            row_ui["mute_btn"].set_style("warn" if peer.locally_muted else "normal")
            vol_pct = 0 if peer.locally_muted else int(round(peer.local_volume * 100))
            if row_ui["vol_pct"] != vol_pct:
                row_ui["vol_pct"] = vol_pct
                row_ui["vol_lbl"].configure(text=f"Volume {vol_pct}%")
            target_val = 0.0 if peer.locally_muted else float(peer.local_volume)
            slider = row_ui["vol_slider"]
            if not getattr(slider, "_dragging", False) and abs(slider.get() - target_val) > 0.01:
                slider.set(target_val, notify=False)

    def _on_peer_volume_change(self, peer_id, val):
        self.app.vc.set_peer_volume(peer_id, val)
        row_ui = self._peer_rows.get(peer_id)
        if row_ui is None:
            return
        muted = float(val) <= 0.001
        vol_pct = 0 if muted else int(round(float(val) * 100))
        if row_ui["vol_pct"] != vol_pct:
            row_ui["vol_pct"] = vol_pct
            row_ui["vol_lbl"].configure(text=f"Volume {vol_pct}%")
        row_ui["mute_btn"].set_text("Unmute" if muted else "Mute")
        row_ui["mute_btn"].set_style("warn" if muted else "normal")
        if muted:
            row_ui["card"].set_border(T.BORDER)

    def _sync_peers_list(self, peers, is_host):
        struct_sig = tuple((p.peer_id, p.is_self, p.is_host, is_host) for p in peers)
        if struct_sig == self._last_peers_struct_sig and all(p.peer_id in self._peer_rows for p in peers):
            for peer in peers:
                self._apply_peer_row_state(self._peer_rows[peer.peer_id], peer)
            return

        self._last_peers_struct_sig = struct_sig
        for w in self._peer_row_widgets.values():
            w.destroy()
        self._peer_row_widgets.clear()
        self._peer_rows.clear()

        for peer in peers:
            is_muted = peer.muted or peer.locally_muted
            border_col = T.GOOD if (peer.active_speaker and not is_muted) else T.BORDER
            card = SurfaceBox(self.peers_list_box, bg=T.SURFACE2, border=border_col, corner=8)
            card.pack(fill="x", pady=(0, dp(8)))

            top = tk.Frame(card, bg=T.SURFACE2)
            top.pack(fill="x", padx=dp(10), pady=(dp(8), dp(4)))

            info_col = tk.Frame(top, bg=T.SURFACE2)
            info_col.pack(side="left", fill="x", expand=True)

            name_row = tk.Frame(info_col, bg=T.SURFACE2)
            name_row.pack(fill="x")
            name_lbl = label(name_row, peer.nickname, size=10, weight="bold", bg=T.SURFACE2)
            name_lbl.pack(side="left", padx=(0, dp(6)))
            if peer.is_self:
                PillBadge(name_row, "YOU", fg=T.ACCENT_HI, bg=T.SURFACE, border=T.BORDER, size=8, corner=5).pack(
                    side="left", padx=(0, dp(4))
                )
            if peer.is_host:
                PillBadge(name_row, "HOST", fg=T.BLUE_HI, bg=T.SURFACE, border=T.BORDER, size=8, corner=5).pack(
                    side="left", padx=(0, dp(4))
                )
            p_lbl, p_col = _platform_badge_style(peer.platform)
            plat_badge = PillBadge(name_row, p_lbl, fg=p_col, bg=T.SURFACE, border=T.BORDER, size=8, corner=5)
            plat_badge.pack(side="left")

            dev_txt = self._peer_dev_text(peer)
            dev_lbl = label(info_col, dev_txt, fg=T.MUTED, size=8, bg=T.SURFACE2)
            dev_lbl.pack(anchor="w", pady=(dp(2), 0))

            actions = tk.Frame(top, bg=T.SURFACE2)
            actions.pack(side="right", padx=(dp(8), 0))
            row_ui = {
                "card": card,
                "name_lbl": name_lbl,
                "plat_badge": plat_badge,
                "dev_lbl": dev_lbl,
                "nickname": peer.nickname,
                "dev_txt": dev_txt,
                "self_badge": None,
                "mute_btn": None,
                "vol_lbl": None,
                "vol_slider": None,
                "vol_pct": None,
            }
            if peer.is_self:
                st_txt = "MUTED" if peer.muted else ("ACTIVE" if peer.active_speaker else "LIVE")
                st_col = T.WARN if peer.muted else (T.GOOD if peer.active_speaker else T.ACCENT_HI)
                self_badge = PillBadge(actions, st_txt, fg=st_col, bg=T.SURFACE, border=T.BORDER, size=8, corner=6)
                self_badge.pack(side="right")
                row_ui["self_badge"] = self_badge
            else:
                mute_btn = FlatButton(
                    actions,
                    "Unmute" if peer.locally_muted else "Mute",
                    lambda pid=peer.peer_id: self._toggle_peer_mute(pid),
                    style="warn" if peer.locally_muted else "normal",
                    size=8,
                    padx=9,
                    pady=4,
                )
                mute_btn.pack(side="left", padx=(0, dp(6) if is_host else 0))
                if is_host:
                    FlatButton(
                        actions,
                        "Kick",
                        lambda pid=peer.peer_id: self._kick_peer(pid),
                        style="danger",
                        size=8,
                        padx=9,
                        pady=4,
                    ).pack(side="left")

                vol_row = tk.Frame(card, bg=T.SURFACE2)
                vol_row.pack(fill="x", padx=dp(10), pady=(0, dp(6)))
                vol_pct = 0 if peer.locally_muted else int(round(peer.local_volume * 100))
                vol_lbl = label(vol_row, f"Volume {vol_pct}%", fg=T.DIM, size=8, bg=T.SURFACE2)
                vol_lbl.pack(side="left", padx=(0, dp(8)))
                s = Slider(
                    vol_row,
                    0.0,
                    1.0,
                    0.0 if peer.locally_muted else peer.local_volume,
                    0.05,
                    default=1.0,
                    command=lambda val, pid=peer.peer_id: self._on_peer_volume_change(pid, val),
                    bg=T.SURFACE2,
                )
                s.pack(side="left", fill="x", expand=True)
                row_ui["mute_btn"] = mute_btn
                row_ui["vol_lbl"] = vol_lbl
                row_ui["vol_slider"] = s
                row_ui["vol_pct"] = vol_pct

            self._peer_row_widgets[peer.peer_id] = card
            self._peer_rows[peer.peer_id] = row_ui

    def _toggle_peer_mute(self, peer_id):
        self.app.vc.set_peer_muted(peer_id)
        self.refresh_slow()

    def _kick_peer(self, peer_id):
        self.app.vc.kick_peer(peer_id)
        self.refresh_slow()

    def _show_invite_qr(self):
        """Show a scannable QR code inviting peers to the active Voice Chat room (no password leaked)."""
        from urllib.parse import urlencode
        from .qr import generate_qr_matrix
        snap = self.app.vc.snapshot()
        if not snap.in_room:
            return
        host_ip = snap.host_ip or self.app.rx.netinfo.best_ip()
        params = {
            "host": host_ip,
            "port": int(snap.port),
            "room": snap.room_name or "",
            "locked": "1" if snap.has_password else "0",
        }
        uri = f"phonemic-vc://join?{urlencode(params)}"
        try:
            matrix = generate_qr_matrix(uri)
        except Exception as exc:
            self.app.notify(f"Could not generate invite QR: {exc}", "error", 5000)
            return

        win = tk.Toplevel(self.app.root)
        win.title(f"Voice Chat Invite — {snap.room_name}")
        win.configure(bg=T.BG)
        win.resizable(False, False)
        win.transient(self.app.root)

        wrap = tk.Frame(win, bg=T.BG)
        wrap.pack(padx=dp(20), pady=dp(16))
        label(wrap, f"Join \"{snap.room_name}\"", size=12, weight="bold", bg=T.BG).pack(pady=(0, dp(4)))
        sub = f"{host_ip}:{snap.port}" + ("  •  Password required" if snap.has_password else "  •  Open room")
        label(wrap, sub, fg=T.MUTED, size=9, bg=T.BG).pack(pady=(0, dp(10)))

        n = len(matrix)
        cell = max(4, dp(5))
        pad = cell * 2
        sz = n * cell + pad * 2
        canvas = tk.Canvas(wrap, width=sz, height=sz, bg="#FFFFFF", highlightthickness=0)
        canvas.pack()
        for y, row in enumerate(matrix):
            for x, dark in enumerate(row):
                if dark:
                    x0 = pad + x * cell
                    y0 = pad + y * cell
                    canvas.create_rectangle(x0, y0, x0 + cell, y0 + cell, fill="#000000", outline="")

        note = "Password is excluded for safety; share it separately." if snap.has_password else "Scan or enter host IP and room name on your phone."
        label(wrap, note, fg=T.DIM, size=8, bg=T.BG).pack(pady=(dp(10), dp(8)))
        FlatButton(wrap, "Close", win.destroy, style="primary", size=9, padx=18, pady=5).pack()

