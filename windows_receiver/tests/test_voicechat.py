"""Tests for PC Voice Chat engine, wire parity, DSP helpers, platform badges, and UI page."""
from __future__ import annotations

import os
import socket
import struct
import sys
import tempfile
import time
import types
import _path  # noqa: F401
import fake_tk; fake_tk.install()

from phonemic.const import VC_FRAME_BYTES, VC_FRAME_SAMPLES, VC_MAGIC_JOIN
from phonemic.voicechat import (
    DiscoveredRoom,
    PeerJitterBuffer,
    VoiceChatManager,
    current_platform_id,
    decode_vc_audio_to_16k_mono,
    discover_rooms,
    encode_ctrl_packet,
    make_password_proof,
    mix_pcm16_weighted,
    normalize_platform_id,
    pack_vc_audio,
    resample_mono_float,
    unpack_vc_audio,
)

try:
    import numpy as np
    HAS_NUMPY = True
except ModuleNotFoundError:
    HAS_NUMPY = False

    class _DummyArr(list):
        dtype = float

        def __init__(self, seq=(), shape=None):
            if isinstance(seq, int):
                seq = [0.0] * seq
            super().__init__(seq)
            self.shape = shape if shape is not None else (len(self),)

        def __truediv__(self, o): return self
        def __rtruediv__(self, o): return self
        def __mul__(self, o): return self
        def __rmul__(self, o): return self
        def __add__(self, o): return self
        def __sub__(self, o): return self
        def astype(self, *a, **k): return self
        def copy(self): return _DummyArr(self, shape=self.shape)
        def setflags(self, *a, **k): pass
        def fill(self, val):
            for i in range(len(self)):
                self[i] = val
        def __getitem__(self, item):
            if isinstance(item, tuple):
                return _DummyArr(self)
            return super().__getitem__(item)
        def __setitem__(self, key, val):
            if isinstance(key, tuple):
                return
            super().__setitem__(key, val)

    class _NpStub(types.ModuleType):
        float32 = float
        float64 = float
        int16 = int
        int32 = int
        uint8 = int
        int8 = int
        inf = float("inf")

        def zeros(self, n, *a, **k):
            if isinstance(n, tuple):
                return _DummyArr(int(n[0]) if n else 0, shape=n)
            return _DummyArr(int(n) if isinstance(n, (int, float)) else 0)

        def ones(self, n, *a, **k):
            if isinstance(n, tuple):
                return _DummyArr([1.0] * (int(n[0]) if n else 0), shape=n)
            return _DummyArr([1.0] * int(n))

        def full(self, n, val, *a, **k):
            if isinstance(n, tuple):
                return _DummyArr([val] * (int(n[0]) if n else 0), shape=n)
            return _DummyArr([val] * int(n))

        def linspace(self, a, b, num=50, *args, **k):
            cnt = max(1, int(num))
            step = (b - a) / max(1, cnt - 1)
            return _DummyArr([a + i * step for i in range(cnt)])

        def interp(self, x_new, x_old, fp):
            return _DummyArr([fp[0] if fp else 0.0] * len(x_new))

        def __getattr__(self, name):
            return lambda *a, **k: _DummyArr()

    np = _NpStub("numpy")
    sys.modules["numpy"] = np

import fake_sd
from phonemic import gui, system
from phonemic.config import ConfigManager
from phonemic.engine import Receiver


def _free_udp_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _walk(w):
    yield w
    for c in list(getattr(w, "children", [])):
        yield from _walk(c)


def _all_texts(w) -> list[str]:
    out = []
    for node in _walk(w):
        opts = getattr(node, "_opts", {})
        txt = opts.get("text")
        if txt:
            out.append(str(txt))
        for item in getattr(node, "items", {}).values():
            if item.get("type") == "text":
                t = item.get("opts", {}).get("text")
                if t:
                    out.append(str(t))
    return out


# 1. Platform normalization & resampling / mixer / jitter buffer tests
assert normalize_platform_id("android", "Pixel 8") == "android"
assert normalize_platform_id("linux", "Ubuntu Desktop") == "linux"
assert normalize_platform_id("windows", "ThinkPad") == "windows"
assert normalize_platform_id("termux", "SM-A107F") == "termux"
assert normalize_platform_id("", "Windows 11 PC") == "windows"
assert normalize_platform_id("", "Arch Linux Workstation") == "linux"
assert normalize_platform_id("", "Termux CLI (SM-A107F)") == "termux"
assert normalize_platform_id("", "Samsung Galaxy S23") == "android"
assert current_platform_id() in ("linux", "windows", "termux")

# Resample 48k -> 16k and stereo 48k -> mono 16k
src48 = np.full(480, 0.25, dtype=np.float32)
res16 = resample_mono_float(src48, 48000, 16000)
assert len(res16) == VC_FRAME_SAMPLES and all(abs(x - 0.25) < 1e-4 for x in res16)

pcm48_stereo = struct.pack("<960h", *([8000] * 960))
norm16 = decode_vc_audio_to_16k_mono(pcm48_stereo, sample_rate=48000, channels=2)
assert len(norm16) == VC_FRAME_BYTES
vals16 = struct.unpack(f"<{VC_FRAME_SAMPLES}h", norm16)
assert all(7950 <= v <= 8010 for v in vals16)

# Weighted mixer + headroom limiting + PeerJitterBuffer fade-in & PLC
f_loud = struct.pack(f"<{VC_FRAME_SAMPLES}h", *([24000] * VC_FRAME_SAMPLES))
mixed_f, db = mix_pcm16_weighted([(f_loud, 1.0), (f_loud, 1.0)])
assert len(mixed_f) == VC_FRAME_SAMPLES
assert max(abs(x) for x in mixed_f) <= 0.99 and db > -6.0

jb = PeerJitterBuffer(prebuffer_frames=3, max_frames=12)
t0 = 10.0
for idx in range(2):
    jb.push(f_loud, now=t0 + idx * 0.01)
    assert jb.pop(now=t0 + idx * 0.01) is None
jb.push(f_loud, now=t0 + 0.02)
first = jb.pop(now=t0 + 0.02)
assert first is not None and len(first) == VC_FRAME_BYTES
assert struct.unpack(f"<{VC_FRAME_SAMPLES}h", first)[0] == 0  # smooth fade-in
assert jb.pop(now=t0 + 0.03) == f_loud
assert jb.pop(now=t0 + 0.04) == f_loud
plc1 = jb.pop(now=t0 + 0.05)
plc2 = jb.pop(now=t0 + 0.06)
plc3 = jb.pop(now=t0 + 0.07)
assert plc1 is not None and plc2 is not None and plc3 is None
print("   PASS vc_dsp_and_platform")


# 2. Loopback LAN discovery, visibility gating, password HMAC auth, peer sync, mute/vol & kick
d = tempfile.mkdtemp()
cfg_host = ConfigManager(os.path.join(d, "host.json"))
cfg_cli = ConfigManager(os.path.join(d, "cli.json"))
cfg_host.data["voicechat"]["nickname"] = "StudioPC"
cfg_cli.data["voicechat"]["nickname"] = "GuestPC"

host_vc = VoiceChatManager(cfg_host, sd_module=fake_sd)
cli_vc = VoiceChatManager(cfg_cli, sd_module=fake_sd)
vc_port = _free_udp_port()

try:
    ok, msg = host_vc.create_room("pc-lounge", password="pw42", visible=False, port=vc_port)
    assert ok, msg

    # Wildcard scan must NOT return hidden room
    hidden_hits = discover_rooms(port=vc_port, timeout=0.35, explicit_host="127.0.0.1")
    assert hidden_hits == [], hidden_hits

    # Named scan DOES return hidden room with host_platform
    exact_hits = discover_rooms(port=vc_port, timeout=0.45, room_name_filter="pc-lounge", explicit_host="127.0.0.1")
    assert len(exact_hits) == 1
    assert exact_hits[0].has_password is True
    assert exact_hits[0].host_platform == host_vc.snapshot().platform

    # Wrong password is rejected
    ok_bad, msg_bad = cli_vc.join_room("pc-lounge", password="wrong", explicit_host="127.0.0.1", port=vc_port)
    assert ok_bad is False and "password" in msg_bad.lower(), msg_bad

    # Toggle visibility ON -> wildcard scan now lists it
    host_vc.set_room_visible(True)
    pub_hits = discover_rooms(port=vc_port, timeout=0.45, explicit_host="127.0.0.1")
    assert len(pub_hits) == 1 and pub_hits[0].is_visible is True

    # Client joins with valid password
    ok_join, msg_join = cli_vc.join_room("pc-lounge", password="pw42", explicit_host="127.0.0.1", port=vc_port)
    assert ok_join, msg_join

    deadline = time.monotonic() + 2.0
    while len(host_vc.snapshot().peers) < 2 and time.monotonic() < deadline:
        time.sleep(0.02)
    h_snap = host_vc.snapshot()
    c_snap = cli_vc.snapshot()
    assert len(h_snap.peers) == 2 and len(c_snap.peers) == 2
    assert all(p.platform in ("linux", "windows") for p in h_snap.peers)

    # Simulate an Android peer joining via raw PMVJ packet and sending a PMVA audio frame
    ext_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ext_sock.bind(("127.0.0.1", 0))
    ext_room = discover_rooms(port=vc_port, timeout=0.45, explicit_host="127.0.0.1")[0]
    ext_proof = make_password_proof("pc-lounge", "pw42", ext_room.nonce)
    ext_join = encode_ctrl_packet(
        VC_MAGIC_JOIN,
        {
            "room_name": "pc-lounge",
            "proof": ext_proof,
            "peer_id": 777,
            "nickname": "PixelUser",
            "device_model": "Pixel 8",
            "platform": "android",
        },
    )
    ext_sock.sendto(ext_join, ("127.0.0.1", vc_port))
    time.sleep(0.15)
    assert any(p.peer_id == 777 and p.platform == "android" for p in host_vc.snapshot().peers)

    # Silent frames (-60 dB) must NOT steal active_speaker
    f_silent = b"\x00" * VC_FRAME_BYTES
    time.sleep(0.60)  # wait past ACTIVE_SPEAKER_HOLD_S
    assert host_vc.snapshot().active_speaker_name == ""
    ext_sock.sendto(pack_vc_audio(host_vc._room_token, 777, 2, f_silent), ("127.0.0.1", vc_port))
    time.sleep(0.06)
    assert host_vc.snapshot().active_speaker_name == ""

    # Loud peer becomes active, and nearly-equal slightly quieter peer does not ping-pong due to hysteresis
    pkt = pack_vc_audio(host_vc._room_token, 777, 3, f_loud)
    assert unpack_vc_audio(pkt) is not None
    ext_sock.sendto(pkt, ("127.0.0.1", vc_port))
    time.sleep(0.08)
    assert host_vc.snapshot().active_speaker_name == "PixelUser"

    # Per-peer local mute & volume on host (including unmute restoration after dragging volume to 0)
    host_vc.set_peer_muted(777, True)
    p777 = next(p for p in host_vc.snapshot().peers if p.peer_id == 777)
    assert p777.locally_muted is True
    host_vc.set_peer_volume(777, 0.35)
    p777 = next(p for p in host_vc.snapshot().peers if p.peer_id == 777)
    assert p777.locally_muted is False and abs(p777.local_volume - 0.35) < 0.01
    host_vc.set_peer_volume(777, 0.0)
    p777 = next(p for p in host_vc.snapshot().peers if p.peer_id == 777)
    assert p777.locally_muted is True
    host_vc.set_peer_muted(777, False)
    p777 = next(p for p in host_vc.snapshot().peers if p.peer_id == 777)
    assert p777.locally_muted is False and abs(p777.local_volume - 0.35) < 0.01

    # Host kicks peer 777
    assert host_vc.kick_peer(777) is True
    assert all(p.peer_id != 777 for p in host_vc.snapshot().peers)
    ext_sock.close()

    # Mute / deafen toggles
    assert cli_vc.toggle_mute() is True
    assert cli_vc.toggle_deafen() is True
    assert cli_vc.snapshot().muted is True and cli_vc.snapshot().deafened is True
finally:
    cli_vc.shutdown()
    host_vc.shutdown()
print("   PASS vc_loopback_room")


# 3. PC GUI VoiceChatPage UI test (Lobby discovered rooms + Active Room 4 platform badges & controls)
d2 = tempfile.mkdtemp()
cfg_ui = ConfigManager(os.path.join(d2, "ui.json"))
cfg_ui.data["network"]["port"] = _free_udp_port()
cfg_ui.data["recording"]["folder"] = os.path.join(d2, "rec")
cfg_ui.data["app"]["first_run_done"] = True
if HAS_NUMPY:
    rx = Receiver(cfg_ui, sd_module=fake_sd, netinfo=system.NetworkInfo())
    rx.start()
    time.sleep(0.15)
else:
    from phonemic.dsp import FX_BASE, VoiceChanger

    class _MockVoice(VoiceChanger):
        def __init__(self):
            self.enabled = False
            self.mode = "Natural Pitch"
            self.pitch_semitones = 0.0
            self.formant_semitones = 0.0
            self.mix = 1.0
            self.active_preset = "Normal (Bypass)"
        def export(self):
            return {"enabled": self.enabled, "mode": self.mode, "pitch_semitones": self.pitch_semitones,
                    "formant_semitones": self.formant_semitones, "mix": self.mix}
        def load(self, data, name=None):
            for k, v in data.items():
                setattr(self, k, v)
            if name is not None:
                self.active_preset = name

    class _MockProc:
        def __init__(self):
            for k, v in FX_BASE.items():
                setattr(self, k, v)
            self.active_preset = "Default (Studio Clean)"
            self.fx_bypass = False
            self.viz_active = False
            self.dsp_ms = 0.2
            self.level_db = -80.0
            self.level_rms = 0.0
            self.clipped = False
            self.gain_reduction_db = 0.0
            self.deess_reduction_db = 0.0
            self.noise_cancel_amount = 0.65
            self.monitor_volume = 0.8
            self.denoiser = types.SimpleNamespace(delay_ms=10.0)
            self.agc = types.SimpleNamespace(gain_db=0.0)
            self.gate = types.SimpleNamespace(is_open=False)
            self.voice_changer = _MockVoice()
            self.analyzer = types.SimpleNamespace(bands=[0.0] * 40, scope=[0.0] * 128)
        def export_fx(self): return {k: getattr(self, k) for k in FX_BASE}
        def apply_fx(self, data, name=None):
            for k, v in data.items(): setattr(self, k, v)
            if name is not None: self.active_preset = name
        def set_param(self, k, v): setattr(self, k, v); return True
        def eq_band(self, n): return {"on": False, "type": "peak", "freq": 1000.0, "gain": 0.0, "q": 1.0}
        def eq_curve_db(self, freqs): return [0.0] * len(freqs)
        @property
        def latency_ms(self): return 0.0

    class _MockPort:
        active = False; error = ""; latency_ms = 5.0; starved = 0; xruns = 0
        class _Ring:
            def level(self): return 0
        ring = _Ring()

    class _MockRx:
        def __init__(self):
            self.config = cfg_ui
            self.sd = fake_sd
            self.processor = _MockProc()
            self.devices = system.list_output_devices(fake_sd)
            self.api = "WASAPI"
            self.main_dev = self.devices[0] if self.devices else None
            self.monitor_dev = self.devices[0] if self.devices else None
            self.main = _MockPort()
            self.monitor = _MockPort()
            self.netinfo = system.NetworkInfo()
            self.net = types.SimpleNamespace(port=cfg_ui.data["network"]["port"], udp_error="", tcp_error="")
            self.jb = types.SimpleNamespace(depth_ms=20.0, target_ms=20.0, late=0, dup=0, grown=0, skipped_total=0, restarts=0, underruns=0, reset=lambda: None)
            self.stats = types.SimpleNamespace(stream_start=0.0, packets=0, lost=0, plc_frames=0, jitter_ms=0.0, reordered=0, loss_pct=0.0, bitrate_kbps=0.0, last_packet=0.0, uptime_s=0.0, reset_session=lambda: None)
            self.recorder = types.SimpleNamespace(active=False, seconds=0.0)
            self.client_streams = {}
            self.client_ip = ""
            self.transport = "UDP"
            self.client_sample_rate = 48000
            self.paused = False; self.monitoring = False; self.gate_closed = False
            self.ptt_active = False; self.ptt_held = False; self.hold_mute = False; self.preview_active = False
            self.log = types.SimpleNamespace(serial=0, entries=[], warn=lambda m: None, error=lambda m: None, info=lambda m: None, text=lambda: "")
        def state(self): return "waiting"
        def latency_estimate_ms(self): return 20.0
        def cat_preview_info(self): return "Default cat", False
        def toggle_pause(self): self.paused = not self.paused; return self.paused
        def toggle_monitor(self): self.monitoring = not self.monitoring; return self.monitoring, ""
        def toggle_recording(self): return False, ""
        def __getattr__(self, name): return lambda *a, **k: None

    rx = _MockRx()
app = gui.App(rx)
try:
    assert "voicechat" in app.page_classes
    app.show_page("voicechat")
    assert "voicechat" in app.pages
    vc_page = app.pages["voicechat"]

    with app.vc._lock:
        app.vc._nearby_rooms = [
            DiscoveredRoom("r1", "droid-room", False, True, "n1", "Ali", "Pixel 8", "android", "192.168.1.10", 5002, 2, 4),
            DiscoveredRoom("r2", "tux-room", True, True, "n2", "Linus", "Ubuntu PC", "linux", "192.168.1.11", 5002, 3, 6),
            DiscoveredRoom("r3", "win-room", False, True, "n3", "WinBox", "ThinkPad", "windows", "192.168.1.12", 5002, 1, 5),
            DiscoveredRoom("r4", "tmx-room", False, True, "n4", "TermuxPhone", "SM-A107F", "termux", "192.168.1.13", 5002, 2, 9),
        ]
    vc_page.refresh_slow()
    lobby_texts = _all_texts(vc_page.lobby_wrap)
    for expected in ("droid-room", "tux-room", "win-room", "tmx-room", "Android", "Linux", "Windows", "Termux"):
        assert expected in lobby_texts, (expected, lobby_texts)

    # Updating room peer_count / rtt_ms must reuse the same room card widgets (no flicker)
    first_room_card = vc_page._room_rows[("192.168.1.10", 5002, "r1")]["card"]
    with app.vc._lock:
        app.vc._nearby_rooms[0] = DiscoveredRoom("r1", "droid-room", False, True, "n1", "Ali", "Pixel 8", "android", "192.168.1.10", 5002, 5, 11)
    vc_page.refresh_slow()
    assert vc_page._room_rows[("192.168.1.10", 5002, "r1")]["card"] is first_room_card

    room_port = _free_udp_port()
    vc_page.var_port.set(str(room_port))
    vc_page.var_make_name.set("multi-os-room")
    vc_page._submit_make()
    assert vc_page._view_mode == "room"

    with app.vc._lock:
        from phonemic.voicechat import _PeerRecord
        app.vc._peers[10] = _PeerRecord(10, "DroidUser", "Pixel 8", "android", "192.168.1.21")
        app.vc._peers[20] = _PeerRecord(20, "LinuxUser", "Fedora", "linux", "192.168.1.22")
        app.vc._peers[30] = _PeerRecord(30, "WinUser", "Surface", "windows", "192.168.1.23")
        app.vc._peers[40] = _PeerRecord(40, "TermuxUser", "Galaxy A10s", "termux", "192.168.1.24")
    vc_page.refresh_slow()
    room_texts = _all_texts(vc_page.room_wrap)
    for expected in ("multi-os-room", "Android", "Linux", "Windows", "Termux", "DroidUser", "LinuxUser", "WinUser", "TermuxUser"):
        assert expected in room_texts, (expected, room_texts)

    # Connected Devices must update active speaker, mute, and volume strictly in-place without recreating widgets
    from phonemic.widgets import T
    card_self = vc_page._peer_rows[1]["card"]
    badge_self = vc_page._peer_rows[1]["self_badge"]
    card_10 = vc_page._peer_rows[10]["card"]
    slider_10 = vc_page._peer_rows[10]["vol_slider"]
    card_20 = vc_page._peer_rows[20]["card"]

    now = time.monotonic()
    with app.vc._lock:
        app.vc._peers[10].last_audio_at = now
        app.vc._peers[10].level_db = -8.0
        app.vc._started_at = now - 5.0
    vc_page.refresh_slow()
    assert vc_page._peer_rows[10]["card"] is card_10
    assert vc_page._peer_rows[10]["vol_slider"] is slider_10
    assert vc_page._peer_rows[20]["card"] is card_20
    assert card_10._box_border == T.GOOD and card_20._box_border == T.BORDER

    # Switch active speaker to peer 20 (-3.5 dB beats peer 10 at -8.0 dB by >3 dB) + tick timer
    with app.vc._lock:
        app.vc._peers[20].last_audio_at = time.monotonic() + 0.05
        app.vc._peers[20].level_db = -3.5
        app.vc._started_at -= 2.0
    vc_page.refresh_slow()
    assert vc_page._peer_rows[1]["card"] is card_self
    assert vc_page._peer_rows[10]["card"] is card_10
    assert vc_page._peer_rows[10]["vol_slider"] is slider_10
    assert vc_page._peer_rows[20]["card"] is card_20
    assert card_20._box_border == T.GOOD and card_10._box_border == T.BORDER
    assert vc_page.active_spk_badge._label._opts["text"] == "Active: LinuxUser"

    # Hysteresis: self at -2.0 dB (<3 dB above peer 20 at -3.5 dB) should NOT ping-pong
    with app.vc._lock:
        app.vc._peers[1].last_audio_at = time.monotonic() + 0.08
        app.vc._peers[1].level_db = -2.0
    vc_page.refresh_slow()
    assert vc_page.active_spk_badge._label._opts["text"] == "Active: LinuxUser"

    # Self louder by >3 dB -> switches active speaker to self with in-place badge update to ACTIVE
    with app.vc._lock:
        app.vc._peers[1].last_audio_at = time.monotonic() + 0.1
        app.vc._peers[1].level_db = 0.0
    vc_page.refresh_slow()
    assert vc_page._peer_rows[1]["card"] is card_self
    assert badge_self._label._opts["text"] == "ACTIVE"

    vc_page._toggle_mute()
    assert app.vc.snapshot().muted is True
    assert vc_page.btn_room_mute.cget("text") == "Unmute Mic"

    # Fast meter check does not error or break state
    vc_page.refresh_fast()

    # Unexpected kick/close surfaces notice in lobby
    app.vc.leave_room("Removed from room by host.")
    vc_page.refresh_slow()
    assert vc_page._view_mode == "lobby"
    assert vc_page.lobby_error_lbl.cget("text") == "Removed from room by host."
    assert not app._err_seen, app._err_seen
finally:
    app.on_close()
print("   PASS vc_gui_page_and_platform_badges")
