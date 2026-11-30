"""Unit and loopback integration tests for PhoneMic Termux CLI (pure stdlib, no numpy required)."""

from __future__ import annotations

import array
import io
import json
import os
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
from contextlib import redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(ROOT)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
WIN_RX_ROOT = os.path.join(REPO_ROOT, "windows_receiver")
if WIN_RX_ROOT not in sys.path:
    sys.path.insert(0, WIN_RX_ROOT)

from phonemic import wire as rx_wire  # noqa: E402
from phonemic_tx import audio_backends, cli, config, discovery, protocol, streamer, tui  # noqa: E402


class _FakeCapture:
    def __init__(self, rate=48000, channels=1, amplitude=8000, fail_after=None):
        self.backend_name = "pulse"
        self.source_label = "fake-sles-mic"
        self.rate = rate
        self.channels = channels
        self.amplitude = amplitude
        self.fail_after = fail_after
        self.reads = 0
        self.closed = False

    def read_frame(self, timeout=1.5):  # noqa: ARG002
        if self.closed:
            return b""
        if self.fail_after is not None and self.reads >= self.fail_after:
            return b""
        self.reads += 1
        time.sleep(0.008)
        n = protocol.frame_samples(self.rate) * self.channels
        arr = array.array("h", [self.amplitude if (i % 2 == 0) else -self.amplitude for i in range(n)])
        return arr.tobytes()

    def stderr_tail(self):
        return ""

    def close(self):
        self.closed = True


def test_protocol_parity_with_receiver_wire():
    # Legacy UDP PM01 / PM02 / PM03
    for rate, magic in ((48000, b"PM01"), (24000, b"PM02"), (16000, b"PM03")):
        nbytes = protocol.frame_payload_bytes(rate, 1, "pcm16")
        pkt = protocol.build_udp_packet(7, rate, 1, "pcm16", b"\x01\x02" * (nbytes // 2))
        assert pkt[:4] == magic
        assert struct.unpack_from(">I", pkt, 4)[0] == 7
        assert len(pkt) == 8 + nbytes

    # Extended PM04 UDP + cross-check with windows_receiver/phonemic/wire.py
    payload24 = protocol.build_silence_payload(44100, 2, "pcm24")
    pkt_pm04 = protocol.build_udp_packet(12, 44100, 2, "pcm24", payload24)
    parsed = rx_wire.parse_pm04_header(pkt_pm04, 0)
    assert parsed == (12, 44100, 2, protocol.FMT_PCM_24, len(payload24)), parsed

    # Framed PM04 TCP cross-check through TcpStreamParser
    parser = rx_wire.TcpStreamParser(default_rate=48000)
    c0 = protocol.build_tcp_chunk(0, 32000, 2, "float32", protocol.build_silence_payload(32000, 2, "float32"))
    c1 = protocol.build_tcp_chunk(1, 32000, 2, "float32", protocol.build_silence_payload(32000, 2, "float32"))
    frames = parser.feed_ex(c0 + c1)
    assert len(frames) == 2
    assert frames[0][0] == 0 and frames[0][2] == 32000 and frames[0][3] == 2 and frames[0][4] == protocol.FMT_PCM_FLOAT32
    assert frames[1][0] == 1

    # Raw TCP compatibility (48k mono pcm16)
    raw_parser = rx_wire.TcpStreamParser(default_rate=48000)
    raw_c = protocol.build_tcp_chunk(0, 48000, 1, "pcm16", b"\x11\x22" * 480)
    assert len(raw_c) == 960
    rframes = raw_parser.feed_ex(raw_c)
    assert len(rframes) == 1 and rframes[0][0] is None and rframes[0][2] == 48000

    # PCM8 silence must be 0x80 centered
    s8 = protocol.build_silence_payload(48000, 1, "pcm8")
    assert len(s8) == 480 and s8 == b"\x80" * 480

    # URI parsing
    u1 = protocol.parse_target_uri("phonemic://192.168.1.42:5555?t=TCP")
    assert (u1.host, u1.port, u1.transport) == ("192.168.1.42", 5555, "tcp")
    u2 = protocol.parse_target_uri("10.0.0.5:6000")
    assert (u2.host, u2.port, u2.transport) == ("10.0.0.5", 6000, None)


def test_conversion_gain_and_metering():
    src = array.array("h", [10000 if (i % 4 < 2) else -10000 for i in range(480)]).tobytes()
    # Downsample 48k mono -> 16k stereo pcm24
    conv = protocol.convert_pcm16_to_target(src, 48000, 1, 16000, 2, "pcm24")
    assert len(conv) == protocol.frame_payload_bytes(16000, 2, "pcm24")

    # Convert to pcm8 & float32
    c8 = protocol.convert_pcm16_to_target(src, 48000, 1, 48000, 1, "pcm8")
    assert len(c8) == 480
    cf = protocol.convert_pcm16_to_target(src, 48000, 1, 48000, 1, "float32")
    assert len(cf) == 480 * 4

    # FrameProcessor gain + peak dBFS + 16-band spectrum
    fp = protocol.FrameProcessor()
    out, lvl, db, wave, spec = fp.process(src, "pcm16", 1, gain_mult=2.0, build_visualizer=True)
    assert len(out) == len(src)
    assert 0.55 < lvl <= 0.70, lvl
    assert -6.0 < db < -2.5, db
    assert len(wave) == 32 and len(spec) == 16 and any(v > 0.0 for v in spec)

    # Clipping safety at high gain
    out_clip, lvl_clip, db_clip, _, _ = fp.process(src, "pcm16", 1, gain_mult=4.0, build_visualizer=False)
    arr_clip = array.array("h")
    arr_clip.frombytes(out_clip)
    assert min(arr_clip) >= -32768 and max(arr_clip) <= 32767
    assert lvl_clip <= 1.0 and db_clip <= 0.0


def test_discovery_pmd0_to_pma1_loopback():
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.settimeout(0.2)
    stop = threading.Event()

    def responder():
        while not stop.is_set():
            try:
                data, addr = srv.recvfrom(128)
            except socket.timeout:
                continue
            except OSError:
                break
            if b"PMD0" in data or b"PM_DISCOVER" in data:
                srv.sendto(b"PMA1 1.4.2 127.0.0.1", addr)

    t = threading.Thread(target=responder, daemon=True)
    t.start()
    try:
        hits = discovery.discover_receivers(
            port=port,
            prefer_usb=True,
            timeout=1.0,
            sweep_subnets=False,
            extra_targets=("127.0.0.1",),
        )
        assert hits, "Expected loopback receiver discovery hit"
        assert hits[0].ip == "127.0.0.1" and hits[0].version == "1.4.2"
    finally:
        stop.set()
        srv.close()
        t.join(timeout=0.5)


def test_udp_and_tcp_streamer_with_remote_mute_and_gain():
    # 1. UDP stream + remote PMP1/PMR1 control
    udp_srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp_srv.bind(("127.0.0.1", 0))
    udp_port = udp_srv.getsockname()[1]
    udp_srv.settimeout(0.5)

    received = []
    client_addr = []
    stop_rx = threading.Event()

    def udp_rx():
        while not stop_rx.is_set():
            try:
                data, addr = udp_srv.recvfrom(4096)
                received.append(data)
                if not client_addr:
                    client_addr.append(addr)
            except socket.timeout:
                continue
            except OSError:
                break

    rx_thread = threading.Thread(target=udp_rx, daemon=True)
    rx_thread.start()

    cfg_u = stream_cfg = streamer.StreamConfig(
        host="127.0.0.1",
        port=udp_port,
        transport="udp",
        sample_rate=48000,
        format="pcm16",
        channels=1,
        gain_db=0.0,
        wakelock=False,
    )
    st = streamer.MicStreamer(cfg_u, capture_factory=lambda **kw: _FakeCapture(kw["rate"], kw["channels"]))
    st.start()
    try:
        deadline = time.monotonic() + 2.0
        while len(received) < 4 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(received) >= 4
        assert received[0][:4] == b"PM01" and len(received[0]) == 968

        # Send remote PMP1 pause command from receiver to sender
        udp_srv.sendto(b"PMP1", client_addr[0])
        deadline = time.monotonic() + 1.5
        while not st.snapshot().muted and time.monotonic() < deadline:
            time.sleep(0.02)
        assert st.snapshot().muted is True and st.snapshot().remote_muted is True

        # Verify muted packet contains silence
        before_mute_len = len(received)
        time.sleep(0.06)
        assert len(received) > before_mute_len
        assert received[-1][8:] == b"\x00" * 960

        # Remote PMR1 unmute
        udp_srv.sendto(b"PMR1", client_addr[0])
        deadline = time.monotonic() + 1.5
        while st.snapshot().muted and time.monotonic() < deadline:
            time.sleep(0.02)
        assert st.snapshot().muted is False

        # Live gain step
        assert st.step_gain_db(6.0) == 6.0
        snap = st.snapshot()
        assert snap.packets_sent >= 5 and snap.wire_mode == "PM01"
    finally:
        st.stop()
        stop_rx.set()
        udp_srv.close()
        rx_thread.join(timeout=0.5)

    # 2. TCP PM04 stream parsed by receiver's TcpStreamParser
    tcp_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    tcp_srv.bind(("127.0.0.1", 0))
    tcp_srv.listen(1)
    tcp_port = tcp_srv.getsockname()[1]
    tcp_chunks = []

    def tcp_rx():
        conn, _ = tcp_srv.accept()
        conn.settimeout(0.5)
        try:
            for _ in range(10):
                chunk = conn.recv(4096)
                if not chunk:
                    break
                tcp_chunks.append(chunk)
        finally:
            conn.close()

    t_rx = threading.Thread(target=tcp_rx, daemon=True)
    t_rx.start()
    cfg_t = streamer.StreamConfig(
        host="127.0.0.1",
        port=tcp_port,
        transport="tcp",
        sample_rate=44100,
        format="pcm24",
        channels=2,
        wakelock=False,
    )
    st_tcp = streamer.MicStreamer(cfg_t, capture_factory=lambda **kw: _FakeCapture(kw["rate"], kw["channels"]))
    st_tcp.start()
    try:
        deadline = time.monotonic() + 2.0
        while not tcp_chunks and time.monotonic() < deadline:
            time.sleep(0.02)
        time.sleep(0.08)
        st_tcp.stop()
        t_rx.join(timeout=1.0)
        parser = rx_wire.TcpStreamParser(default_rate=48000)
        frames = parser.feed_ex(b"".join(tcp_chunks))
        assert len(frames) >= 2
        assert frames[0][2] == 44100 and frames[0][3] == 2 and frames[0][4] == protocol.FMT_PCM_24
    finally:
        st_tcp.stop()
        tcp_srv.close()


def test_backend_ranking_and_advisor_when_missing():
    # Case 1: No capture tools installed, only termux-microphone-record -> triggers advisor
    with mock.patch("shutil.which", side_effect=lambda name: "/bin/tmr" if name == "termux-microphone-record" else None), \
         mock.patch.object(audio_backends, "_probe_sounddevice_inputs", return_value=(False, "missing", [])), \
         mock.patch.object(audio_backends, "is_termux_env", return_value=True):
        rep = audio_backends.inspect_environment(auto_start_pulse=False, include_termux_telemetry=False)
        assert rep.preferred_backend is None
        assert rep.has_termux_api_mic is True
        advice = audio_backends.format_backend_advice(rep)
        assert "pkg install pulseaudio" in advice
        assert "pkg install sox" in advice
        assert "termux-microphone-record" in advice

    # Case 2: PulseAudio + SoX both available -> prefers pulse
    with mock.patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}" if name in ("parec", "pactl", "pulseaudio", "rec") else None), \
         mock.patch.object(audio_backends, "_ensure_pulse_daemon", return_value=(True, "running")), \
         mock.patch.object(audio_backends, "_list_pulse_sources", return_value=[audio_backends.CaptureDevice("pulse", "sles", "OpenSL ES", is_default=True)]), \
         mock.patch.object(audio_backends, "_probe_sounddevice_inputs", return_value=(False, "missing", [])):
        rep2 = audio_backends.inspect_environment(auto_start_pulse=False, include_termux_telemetry=False)
        assert rep2.preferred_backend == "pulse"


def test_config_tui_narrow_layout_and_cli_commands():
    with tempfile.TemporaryDirectory() as tmp:
        cfg_path = os.path.join(tmp, "config.json")
        store = config.ConfigStore(cfg_path)
        data = store.load()
        assert data["port"] == 5001
        data["host"] = "192.168.1.99"
        data["format"] = "pcm24"
        store.save()

        store2 = config.ConfigStore(cfg_path)
        reloaded = store2.load()
        assert reloaded["host"] == "192.168.1.99" and reloaded["format"] == "pcm24"

        # Narrow 44-col Termux TUI render check
        snap = streamer.TelemetrySnapshot(
            state="streaming",
            status_message="Streaming (UDP)",
            host="192.168.1.99",
            port=5001,
            transport="udp",
            wire_mode="PM04",
            sample_rate=48000,
            format="pcm24",
            format_label="PCM 24-bit",
            channels=2,
            estimated_kbps=2304,
            gain_db=3.0,
            backend_name="pulse",
            capture_source="sles",
            packets_sent=1234,
            bytes_sent=456789,
            packet_rate_hz=100.0,
            peak_db=-12.3,
            level=0.24,
            rms=0.18,
            spectrum=[0.2 * ((i % 4) + 1) for i in range(16)],
            local_ips=[discovery.NetworkInterfaceInfo("wlan0", "192.168.1.55", 24, "192.168.1.255", "192.168.1", "wifi")],
            wakelock_active=True,
        )
        out = tui.render_dashboard(snap, show_info=True, meter_style="spectrum", width=44, color=False)
        assert "STREAMING" in out and "INFO & DEVICE DETAILS" in out and "wlan0:192.168.1.55" in out

        # CLI info --json and receive placeholder
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["info", "--config", cfg_path, "--json"])
        assert rc == 0
        parsed_info = json.loads(buf.getvalue())
        assert parsed_info["config"]["host"] == "192.168.1.99"
        assert "PM04 (extended)" in parsed_info["wire_protocols"]

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = cli.main(["receive"])
        assert rc2 == 0 and "future" in buf2.getvalue().lower()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("PASS", name)
