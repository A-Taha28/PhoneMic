"""Unit and loopback integration tests for PhoneMic Termux CLI (`phonemic`, pure stdlib)."""

from __future__ import annotations

import array
import io
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(ROOT)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
WIN_RX_ROOT = os.path.join(REPO_ROOT, "windows_receiver")
if WIN_RX_ROOT not in sys.path:
    sys.path.insert(0, WIN_RX_ROOT)

from phonemic import wire as rx_wire  # noqa: E402
from phonemic_tx import (  # noqa: E402
    audio_backends,
    cli,
    config,
    diagnostics,
    discovery,
    protocol,
    settings_menu,
    streamer,
    tui,
    updater,
    vc_protocol,
    voicechat,
    voicechat_tui,
)


class _FakeCapture:
    def __init__(self, rate=48000, channels=1, amplitude=8000, fail_after=None, hw_rate=None, hw_channels=None, backend_name="pulse"):
        self.backend_name = backend_name
        self.source_label = "fake-sles-mic"
        self.rate = rate
        self.channels = channels
        self.hw_rate = rate if hw_rate is None else hw_rate
        self.hw_channels = channels if hw_channels is None else hw_channels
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
    for rate, magic in ((48000, b"PM01"), (24000, b"PM02"), (16000, b"PM03")):
        nbytes = protocol.frame_payload_bytes(rate, 1, "pcm16")
        pkt = protocol.build_udp_packet(7, rate, 1, "pcm16", b"\x01\x02" * (nbytes // 2))
        assert pkt[:4] == magic
        assert struct.unpack_from(">I", pkt, 4)[0] == 7
        assert len(pkt) == 8 + nbytes

    payload24 = protocol.build_silence_payload(44100, 2, "pcm24")
    pkt_pm04 = protocol.build_udp_packet(12, 44100, 2, "pcm24", payload24)
    parsed = rx_wire.parse_pm04_header(pkt_pm04, 0)
    assert parsed == (12, 44100, 2, protocol.FMT_PCM_24, len(payload24)), parsed

    parser = rx_wire.TcpStreamParser(default_rate=48000)
    c0 = protocol.build_tcp_chunk(0, 32000, 2, "float32", protocol.build_silence_payload(32000, 2, "float32"))
    c1 = protocol.build_tcp_chunk(1, 32000, 2, "float32", protocol.build_silence_payload(32000, 2, "float32"))
    frames = parser.feed_ex(c0 + c1)
    assert len(frames) == 2
    assert frames[0][0] == 0 and frames[0][2] == 32000 and frames[0][3] == 2 and frames[0][4] == protocol.FMT_PCM_FLOAT32
    assert frames[1][0] == 1

    raw_parser = rx_wire.TcpStreamParser(default_rate=48000)
    raw_c = protocol.build_tcp_chunk(0, 48000, 1, "pcm16", b"\x11\x22" * 480)
    assert len(raw_c) == 960
    rframes = raw_parser.feed_ex(raw_c)
    assert len(rframes) == 1 and rframes[0][0] is None and rframes[0][2] == 48000

    s8 = protocol.build_silence_payload(48000, 1, "pcm8")
    assert len(s8) == 480 and s8 == b"\x80" * 480

    u1 = protocol.parse_target_uri("phonemic://192.168.1.42:5555?t=TCP")
    assert (u1.host, u1.port, u1.transport) == ("192.168.1.42", 5555, "tcp")
    u2 = protocol.parse_target_uri("10.0.0.5:6000")
    assert (u2.host, u2.port, u2.transport) == ("10.0.0.5", 6000, None)


def test_conversion_gain_and_metering():
    src = array.array("h", [10000 if (i % 4 < 2) else -10000 for i in range(480)]).tobytes()
    conv = protocol.convert_pcm16_to_target(src, 48000, 1, 16000, 2, "pcm24")
    assert len(conv) == protocol.frame_payload_bytes(16000, 2, "pcm24")

    c8 = protocol.convert_pcm16_to_target(src, 48000, 1, 48000, 1, "pcm8")
    assert len(c8) == 480
    cf = protocol.convert_pcm16_to_target(src, 48000, 1, 48000, 1, "float32")
    assert len(cf) == 480 * 4

    fp = protocol.FrameProcessor()
    out, lvl, db, wave, spec = fp.process(src, "pcm16", 1, gain_mult=2.0, build_visualizer=True)
    assert len(out) == len(src)
    assert 0.55 < lvl <= 0.70, lvl
    assert -6.0 < db < -2.5, db
    assert len(wave) == 32 and len(spec) == 16 and any(v > 0.0 for v in spec)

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
                srv.sendto(b"PMA1 1.4.4 127.0.0.1", addr)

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
        assert hits[0].ip == "127.0.0.1" and hits[0].version == "1.4.4"
    finally:
        stop.set()
        srv.close()
        t.join(timeout=0.5)


def test_udp_and_tcp_streamer_with_remote_mute_and_gain():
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

    cfg_u = streamer.StreamConfig(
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

        udp_srv.sendto(b"PMP1", client_addr[0])
        deadline = time.monotonic() + 1.5
        while not st.snapshot().muted and time.monotonic() < deadline:
            time.sleep(0.02)
        assert st.snapshot().muted is True and st.snapshot().remote_muted is True

        time.sleep(0.03)
        before_mute_len = len(received)
        time.sleep(0.25)
        after_short_mute = len(received)
        # Should NOT stream 100 pkt/s while muted (at most 1 silence flush frame)
        assert after_short_mute - before_mute_len <= 1, after_short_mute - before_mute_len
        assert st.snapshot().packets_suppressed >= 5
        assert received[-1][8:] == b"\x00" * 960

        # Over ~0.85s muted, 1-2 keepalive silence packets arrive to keep PC receiver alive
        time.sleep(0.85)
        after_keepalive = len(received)
        assert 1 <= (after_keepalive - before_mute_len) <= 3, after_keepalive - before_mute_len
        assert received[-1][8:] == b"\x00" * 960

        udp_srv.sendto(b"PMR1", client_addr[0])
        deadline = time.monotonic() + 1.5
        while st.snapshot().muted and time.monotonic() < deadline:
            time.sleep(0.02)
        assert st.snapshot().muted is False

        assert st.step_gain_db(6.0) == 6.0
        deadline = time.monotonic() + 1.5
        while st.snapshot().rms_db <= -60.0 and time.monotonic() < deadline:
            time.sleep(0.01)
        snap = st.snapshot()
        assert snap.packets_sent >= 5 and snap.wire_mode == "PM01"
        assert snap.frame_samples == 480 and snap.frame_bytes == 960
        assert snap.rms_db > -60.0 and snap.peak_hold_db > -60.0
        assert len(snap.events) >= 2
    finally:
        st.stop()
        stop_rx.set()
        udp_srv.close()
        rx_thread.join(timeout=0.5)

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


def test_backend_ranking_and_first_run_dependency_prompt():
    with mock.patch("shutil.which", side_effect=lambda name: "/bin/tmr" if name == "termux-microphone-record" else None), \
         mock.patch.object(audio_backends, "_probe_sounddevice_inputs", return_value=(False, "missing", [])), \
         mock.patch.object(audio_backends, "is_termux_env", return_value=True):
        rep = audio_backends.inspect_environment(auto_start_pulse=False, include_termux_telemetry=False)
        assert rep.preferred_backend is None
        assert rep.has_termux_api_mic is True
        advice = audio_backends.format_backend_advice(rep)
        assert "pkg install pulseaudio" in advice
        assert "pkg install sox" in advice
        assert "phonemic permission" in advice

        # First-run prompt should explain packages and allow skipping ('n') or installing ('1')
        out_skip = []
        with mock.patch("shutil.which", side_effect=lambda name: "/bin/pkg" if name == "pkg" else None):
            audio_backends.run_first_run_setup(
                report=rep,
                interactive=True,
                input_fn=lambda _prompt: "n",
                print_fn=out_skip.append,
                runner=mock.Mock(),
            )
        joined_skip = "\n".join(out_skip)
        assert "pulseaudio" in joined_skip and "sox" in joined_skip and "termux-api" in joined_skip
        assert "Skipped dependency installation" in joined_skip

        cmds = []

        def fake_runner(cmd, check=False):  # noqa: ARG001
            cmds.append(cmd)
            m = mock.Mock()
            m.returncode = 0
            return m

        out_inst = []
        with mock.patch("shutil.which", side_effect=lambda name: "/bin/pkg" if name == "pkg" else None):
            audio_backends.run_first_run_setup(
                report=rep,
                interactive=True,
                input_fn=lambda _prompt: "1",
                print_fn=out_inst.append,
                runner=fake_runner,
            )
        assert ["pkg", "install", "-y", "pulseaudio", "sox"] in cmds

    with mock.patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}" if name in ("parec", "pactl", "pulseaudio", "rec") else None), \
         mock.patch.object(audio_backends, "_ensure_pulse_daemon", return_value=(True, "running")), \
         mock.patch.object(audio_backends, "_list_pulse_sources", return_value=[audio_backends.CaptureDevice("pulse", "sles", "OpenSL ES", is_default=True)]), \
         mock.patch.object(audio_backends, "_probe_sounddevice_inputs", return_value=(False, "missing", [])):
        rep2 = audio_backends.inspect_environment(auto_start_pulse=False, include_termux_telemetry=False)
        assert rep2.preferred_backend == "pulse"


def test_mic_permission_assistant_termux_api_and_plain_termux():
    # Probe: live non-zero frames pass
    with mock.patch.object(audio_backends, "open_capture_stream", return_value=_FakeCapture(amplitude=6000)):
        ok_probe = audio_backends.probe_mic_capture(backend="pulse", duration_sec=0.04)
        assert ok_probe.ok is True and ok_probe.all_zero is False and ok_probe.frames_read >= 3

    # Probe: all-zero frames flag permission_suspected on Termux
    with mock.patch.object(audio_backends, "open_capture_stream", return_value=_FakeCapture(amplitude=0)), \
         mock.patch.object(audio_backends, "is_termux_env", return_value=True):
        zero_probe = audio_backends.probe_mic_capture(backend="pulse", duration_sec=0.04)
        assert zero_probe.ok is False and zero_probe.all_zero is True and zero_probe.permission_suspected is True

    # Assistant WITH Termux:API -> option [1] triggers runtime mic dialog, then [5] passes
    fake_rep_api = audio_backends.EnvironmentReport(
        is_termux=True,
        platform="linux",
        python_version="3.11",
        termux_version="0.118",
        android_release="14",
        device_model="Pixel",
        binaries={"termux-microphone-record": True, "su": False, "am": True},
        backends=[],
        preferred_backend="pulse",
        has_termux_api_mic=True,
        has_wakelock=True,
    )
    probe_seq = [
        audio_backends.MicProbeResult(False, "pulse", "sles", 3, -60.0, True, True, detail="All zeros"),
        audio_backends.MicProbeResult(True, "pulse", "sles", 5, -18.0, False, False, detail="OK"),
    ]
    answers = iter(["1", "5"])
    logs = []
    with mock.patch.object(audio_backends, "inspect_environment", return_value=fake_rep_api), \
         mock.patch.object(audio_backends, "probe_mic_capture", side_effect=probe_seq), \
         mock.patch.object(audio_backends, "_check_termux_manifest_mic_declared", return_value=(False, "com.termux APK omits RECORD_AUDIO")), \
         mock.patch.object(audio_backends, "_prompt_termux_api_mic_permission", return_value=(True, "Termux:API OK")) as m_api:
        res = audio_backends.run_mic_permission_assistant(
            interactive=True,
            input_fn=lambda _p: next(answers),
            print_fn=logs.append,
        )
    assert res is True
    assert m_api.called

    # Assistant WITHOUT Termux:API -> option [3] opens Android Settings & [4] runs root grant
    fake_rep_no_api = audio_backends.EnvironmentReport(
        is_termux=True,
        platform="linux",
        python_version="3.11",
        termux_version="0.118",
        android_release="13",
        device_model="Galaxy",
        binaries={"termux-microphone-record": False, "su": True, "am": True},
        backends=[],
        preferred_backend=None,
        has_termux_api_mic=False,
        has_wakelock=False,
    )
    answers2 = iter(["3", "4", "q"])
    logs2 = []
    with mock.patch.object(audio_backends, "inspect_environment", return_value=fake_rep_no_api), \
         mock.patch.object(audio_backends, "_check_termux_manifest_mic_declared", return_value=(True, "declared")), \
         mock.patch.object(audio_backends, "_open_android_app_permissions", return_value=(True, "Opened settings")) as m_am, \
         mock.patch.object(audio_backends, "_try_root_grant_mic", return_value=(True, "Root granted")) as m_su:
        res2 = audio_backends.run_mic_permission_assistant(
            interactive=True,
            input_fn=lambda _p: next(answers2),
            print_fn=logs2.append,
        )
    assert res2 is False
    m_am.assert_called_once_with("com.termux")
    m_su.assert_any_call("com.termux")
    m_su.assert_any_call("com.termux.api")


def test_termux_api_live_bridge_and_ipc_diagnostics():
    # 1. On Termux, if PulseAudio only exposes auto_null.monitor, pulse/sox/ffmpeg are NOT ready
    #    and `termux-api` (termux-microphone-record + ffmpeg) is automatically selected!
    bins_map = {
        "parec": "/usr/bin/parec",
        "pactl": "/usr/bin/pactl",
        "pulseaudio": "/usr/bin/pulseaudio",
        "rec": "/usr/bin/rec",
        "ffmpeg": shutil.which("ffmpeg"),
        "termux-microphone-record": "/usr/bin/termux-microphone-record",
    }
    mon_only = [audio_backends.CaptureDevice("pulse", "auto_null.monitor", "auto_null.monitor", note="output monitor")]
    with mock.patch("shutil.which", side_effect=lambda name: bins_map.get(name)), \
         mock.patch.object(audio_backends, "is_termux_env", return_value=True), \
         mock.patch.object(audio_backends, "_ensure_pulse_daemon", return_value=(True, "running")), \
         mock.patch.object(audio_backends, "_list_pulse_sources", return_value=mon_only), \
         mock.patch.object(audio_backends, "_probe_sounddevice_inputs", return_value=(False, "missing", [])):
        rep = audio_backends.inspect_environment(auto_start_pulse=False, include_termux_telemetry=False)
        pulse_b = next(b for b in rep.backends if b.name == "pulse")
        api_b = next(b for b in rep.backends if b.name == "termux-api")
        assert pulse_b.ready is False
        assert api_b.ready is True
        assert rep.preferred_backend == "termux-api"

    # 2. IPC timeout detects missing / signature-mismatched Termux:API app
    with mock.patch("shutil.which", side_effect=lambda name: "/usr/bin/tmr" if name == "termux-microphone-record" else None), \
         mock.patch.object(audio_backends, "_run_quick", return_value=(124, "", "Timed out")):
        ok_ipc, msg_ipc = audio_backends.probe_termux_api_ipc(timeout=0.5)
        assert ok_ipc is False and "mismatch" in msg_ipc.lower()

    # 3. Clean Android env strips LD_PRELOAD when calling `am start --user 0`
    captured_calls = []

    def fake_run_quick(cmd, timeout=2.5, clean_android_env=False):
        captured_calls.append((cmd, clean_android_env))
        return 0, "Starting: Intent", ""

    with mock.patch.dict(os.environ, {"LD_PRELOAD": "/data/data/com.termux/files/usr/lib/libtermux-exec.so"}), \
         mock.patch("os.path.exists", side_effect=lambda p: p == "/system/bin/am"), \
         mock.patch.object(audio_backends, "_run_quick", side_effect=fake_run_quick):
        ok_am, _ = audio_backends._open_android_app_permissions("com.termux.api")
        assert ok_am is True
        assert captured_calls[0][1] is True and "--user" in captured_calls[0][0]
        assert "LD_PRELOAD" not in audio_backends._android_clean_env()

    # 4. End-to-end Termux:API live AMR-WB stream decode via real FFmpeg (if ffmpeg is installed)
    ff_real = shutil.which("ffmpeg")
    if ff_real:
        with tempfile.TemporaryDirectory() as tmp:
            amr_target = os.path.join(tmp, "live_mic.amr")

            def fake_which(name):
                if name == "ffmpeg":
                    return ff_real
                if name == "termux-microphone-record":
                    return "/usr/bin/termux-microphone-record"
                return None

            def fake_quick(cmd, timeout=2.5, clean_android_env=False):  # noqa: ARG001
                if "-f" in cmd:
                    out_path = cmd[cmd.index("-f") + 1]
                    # Write real AMR-WB frames (9-byte header + 10x 20ms mode-8 frames = 200ms)
                    frame = b"\x44" + (b"\x55" * 60)
                    with open(out_path, "wb") as fh:
                        fh.write(b"#!AMR-WB\n" + frame * 10)
                return 0, "", ""

            with mock.patch("shutil.which", side_effect=fake_which), \
                 mock.patch.object(audio_backends, "probe_termux_api_ipc", return_value=(True, "ok")), \
                 mock.patch.object(audio_backends, "_pick_termux_api_temp_path", return_value=amr_target), \
                 mock.patch.object(audio_backends, "_run_quick", side_effect=fake_quick):
                cap = audio_backends.open_capture_stream(backend="termux-api", rate=48000, channels=1)
                try:
                    pcm = cap.read_frame(timeout=2.0)
                    assert cap.backend_name == "termux-api"
                    assert len(pcm) == 960, len(pcm)
                finally:
                    cap.close()


def test_config_cli_settings_menu_and_diagnostics():
    with tempfile.TemporaryDirectory() as tmp:
        cfg_path = os.path.join(tmp, "config.json")
        store = config.ConfigStore(cfg_path)
        data = store.load()
        assert data["port"] == 5001 and data["first_run_done"] is False

        # Test aliases and set_value / get_value via CLI `phonemic config`
        buf = io.StringIO()
        with redirect_stdout(buf):
            assert cli.main(["config", "set", "host", "192.168.1.99", "--config", cfg_path]) == 0
            assert cli.main(["config", "set", "rate", "balanced", "--config", cfg_path]) == 0
            assert cli.main(["config", "set", "fmt", "pcm24", "--config", cfg_path]) == 0
            assert cli.main(["config", "set", "ch", "stereo", "--config", cfg_path]) == 0
            assert cli.main(["config", "set", "gain", "3.5", "--config", cfg_path]) == 0
            assert cli.main(["config", "set", "gain", "-3.0", "--config", cfg_path]) == 0
            assert cli.main(["config", "set", "gain", "3.5", "--config", cfg_path]) == 0
            assert cli.main(["config", "get", "sample_rate", "--config", cfg_path]) == 0

        assert "24000" in buf.getvalue()
        reloaded = config.ConfigStore(cfg_path).load()
        assert reloaded["host"] == "192.168.1.99"
        assert reloaded["sample_rate"] == 24000
        assert reloaded["format"] == "pcm24"
        assert reloaded["channels"] == 2
        assert reloaded["gain_db"] == 3.5

        # Interactive numbered settings menu edit + save
        menu_inputs = iter(["3", "7", "q"])  # toggle UDP->TCP, Stereo->Mono, Quit
        menu_logs = []
        assert settings_menu.run_settings_menu(
            config.ConfigStore(cfg_path),
            color=False,
            input_fn=lambda _p: next(menu_inputs),
            print_fn=menu_logs.append,
        ) == 0
        reloaded2 = config.ConfigStore(cfg_path).load()
        assert reloaded2["transport"] == "tcp" and reloaded2["channels"] == 1

        # Diagnostics JSON & formatted text output
        diag_rep = diagnostics.run_diagnostics(config_path=cfg_path, run_mic_probe=False, run_discovery=False)
        assert any(c.name == "Protocol & DSP" and c.status == "PASS" for c in diag_rep.checks)
        diag_text = diagnostics.format_diagnostics(diag_rep, color=False)
        assert "Full Diagnostics" in diag_text and "Protocol & DSP:" in diag_text

        buf_diag = io.StringIO()
        with redirect_stdout(buf_diag):
            rc_d = cli.main(["diagnostic", "--config", cfg_path, "--no-mic", "--no-scan", "--json"])
        parsed_diag = json.loads(buf_diag.getvalue())
        assert "overall" in parsed_diag and any(c["name"] == "Protocol & DSP" for c in parsed_diag["checks"])
        assert rc_d in (0, 1)


def test_tui_responsive_layouts_and_cli_launcher():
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
        frame_samples=480,
        frame_bytes=2880,
        estimated_kbps=2304,
        actual_kbps=2310.4,
        gain_db=3.0,
        gain_mult=1.41,
        backend_name="pulse",
        capture_source="sles",
        capture_rate=48000,
        capture_channels=2,
        packets_sent=1234,
        bytes_sent=456789,
        packet_rate_hz=100.0,
        peak_db=-12.3,
        peak_hold_db=-8.0,
        rms_db=-16.4,
        level=0.24,
        rms=0.15,
        clips=1,
        spectrum=[0.2 * ((i % 4) + 1) for i in range(16)],
        local_ips=[discovery.NetworkInterfaceInfo("wlan0", "192.168.1.55", 24, "192.168.1.255", "192.168.1", "wifi")],
        wakelock_active=True,
        last_event="Connected (UDP) -> 192.168.1.99:5001",
        events=["12:00:01 Starting UDP stream", "12:00:02 Connected (UDP) -> 192.168.1.99:5001"],
    )

    extra = {
        "device_model": "Pixel 8",
        "android_release": "14",
        "battery": {"percentage": 82, "status": "DISCHARGING"},
        "is_termux": True,
        "termux_version": "0.118.1",
        "python_version": "3.11.2",
        "config_path": "/data/data/com.termux/files/home/.config/phonemic-termux/config.json",
    }

    # Wide 2-column landscape layout (96 & 128 cols, color ON and OFF) with exact box border alignment
    for w_cols in (96, 128):
        for use_col in (False, True):
            wide = tui.render_dashboard(snap, show_info=True, meter_style="spectrum", width=w_cols, color=use_col, extra_info=extra)
            assert "INPUT SIGNAL" in wide and "STREAM & TELEMETRY" in wide and "DEVICE, NETWORK & EVENTS" in wide
            assert "CLIP x1" in wide and "-8.0" in wide and "-16.4" in wide
            assert "Live 10 ms/pkt" in wide and "Direct 48000 Hz" in wide and "Pixel 8" in wide
            for ln in wide.splitlines():
                plain = tui._ANSI_RE.sub("", ln)
                if plain.startswith(("┌─ DEVICE", "┌─ INPUT SIGNAL")):
                    assert len(plain) == w_cols, (w_cols, len(plain), plain)

    # Muted state dashboard check (must NOT show 'pkts saved' / 'skipped' or source switcher)
    muted_snap = streamer.TelemetrySnapshot(
        state="muted",
        status_message="Muted",
        host="192.168.1.99",
        port=5001,
        sample_rate=48000,
        channels=2,
        capture_rate=16000,
        capture_channels=1,
        muted=True,
        packets_suppressed=240,
    )
    muted_out = tui.render_dashboard(muted_snap, show_info=True, meter_style="spectrum", width=96, color=False)
    assert "PAUSED" in muted_out and "Keepalive 0.8s" in muted_out
    assert "Mic 16000Hz mono -> Stream 48000Hz stereo" in muted_out
    assert "[A] Source" not in muted_out
    assert "pkts saved" not in muted_out and "skipped" not in muted_out

    # Narrow 44-col Termux layout
    narrow = tui.render_dashboard(snap, show_info=True, meter_style="wave", width=44, color=False)
    assert "STREAMING" in narrow and "wlan0:192.168.1.55" in narrow and "WAVE" in narrow
    for ln in narrow.splitlines():
        if ln.startswith(("┌", "│", "└")):
            assert len(ln) == 44, (len(ln), ln)

    # Direct `./phonemic --help` subprocess check
    launcher = os.path.join(ROOT, "phonemic")
    proc = subprocess.run([sys.executable, launcher, "--help"], capture_output=True, text=True, check=False)
    assert proc.returncode == 0
    assert "usage: phonemic" in proc.stdout
    assert "diagnostic" in proc.stdout and "permission" in proc.stdout and "config" in proc.stdout


def test_termux_api_reports_true_hw_capture_rate_and_channels():
    # Audio source setting was removed cleanly from config & CLI
    assert "audio_source" not in config.DEFAULT_CONFIG
    with tempfile.TemporaryDirectory() as tmp:
        cfg_path = os.path.join(tmp, "config.json")
        assert cli.main(["config", "set", "source", "camcorder", "--config", cfg_path]) == 2

    # MicStreamer tracks true hw_rate/hw_channels independently from decoded PCM output rate/channels
    udp_srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp_srv.bind(("127.0.0.1", 0))
    udp_port = udp_srv.getsockname()[1]

    cfg = streamer.StreamConfig(
        host="127.0.0.1",
        port=udp_port,
        transport="udp",
        sample_rate=48000,
        channels=2,
        wakelock=False,
    )
    st = streamer.MicStreamer(
        cfg,
        capture_factory=lambda **kw: _FakeCapture(
            kw["rate"],
            kw["channels"],
            hw_rate=16000,
            hw_channels=1,
            backend_name="termux-api",
        ),
    )
    st.start()
    try:
        deadline = time.monotonic() + 2.0
        while st.snapshot().packets_sent < 1 and time.monotonic() < deadline:
            time.sleep(0.01)
        snap = st.snapshot()
        assert snap.capture_rate == 16000
        assert snap.capture_channels == 1
        assert snap.sample_rate == 48000
        assert snap.channels == 2
        rendered = tui.render_dashboard(snap, show_info=True, width=96, color=False)
        assert "Mic 16000Hz mono -> Stream 48000Hz stereo" in rendered
        assert "Direct 48000 Hz" not in rendered
        as_dict = tui.snapshot_to_dict(snap)
        assert as_dict["capture_rate"] == 16000 and as_dict["capture_channels"] == 1
        assert "audio_source" not in as_dict
    finally:
        st.stop()
        udp_srv.close()

    # `phonemic info` clarifies Termux:API 16 kHz mono AMR-WB capture path
    fake_rep = audio_backends.EnvironmentReport(
        is_termux=True,
        platform="linux",
        python_version="3.11",
        termux_version="0.118",
        android_release="14",
        device_model="Pixel",
        binaries={},
        backends=[],
        preferred_backend="termux-api",
        has_termux_api_mic=True,
        has_wakelock=True,
    )
    with tempfile.TemporaryDirectory() as tmp:
        cfg_path = os.path.join(tmp, "config.json")
        buf = io.StringIO()
        with mock.patch.object(cli, "inspect_environment", return_value=fake_rep), \
             redirect_stdout(buf):
            assert cli.main(["info", "--config", cfg_path]) == 0
        info_out = buf.getvalue()
        assert "16 kHz mono AMR-WB (upsampled by FFmpeg to stream rate)" in info_out
        assert "Audio Source" not in info_out

    # Real Termux:API stream reports rate=48000, channels=2 (PCM pipe) while hw_rate=16000, hw_channels=1
    ff_real = shutil.which("ffmpeg")
    if ff_real:
        with tempfile.TemporaryDirectory() as tmp:
            amr_target = os.path.join(tmp, "live_48k_2ch.amr")

            def fake_which(name):
                if name == "ffmpeg":
                    return ff_real
                if name == "termux-microphone-record":
                    return "/usr/bin/termux-microphone-record"
                return None

            def fake_quick(cmd, timeout=2.5, clean_android_env=False):  # noqa: ARG001
                if "-f" in cmd:
                    out_path = cmd[cmd.index("-f") + 1]
                    frame = b"\x44" + (b"\x55" * 60)
                    with open(out_path, "wb") as fh:
                        fh.write(b"#!AMR-WB\n" + frame * 8)
                return 0, "", ""

            with mock.patch("shutil.which", side_effect=fake_which), \
                 mock.patch.object(audio_backends, "probe_termux_api_ipc", return_value=(True, "ok")), \
                 mock.patch.object(audio_backends, "_pick_termux_api_temp_path", return_value=amr_target), \
                 mock.patch.object(audio_backends, "_run_quick", side_effect=fake_quick):
                cap = audio_backends.open_capture_stream(backend="termux-api", rate=48000, channels=2)
                try:
                    pcm = cap.read_frame(timeout=2.0)
                    assert len(pcm) == 1920
                    assert cap.rate == 48000 and cap.channels == 2
                    assert cap.hw_rate == 16000 and cap.hw_channels == 1
                    assert "16k mono" in cap.source_label
                finally:
                    cap.close()



def test_posix_key_swallows_escape_sequences_and_pulse_hw_spec():
    def poll_seq(seq_str):
        chars = list(seq_str)
        return tui._read_posix_key(
            lambda _t: bool(chars),
            lambda n: ("".join(chars[:n]), chars.__delitem__(slice(0, n)))[0],
            timeout=0.0,
        )

    for esc in ("\x1b[C", "\x1b[F", "\x1b[A", "\x1b[15~", "\x1bOP"):
        assert poll_seq(esc) == "", repr(esc)
    assert poll_seq("c") == "c"
    assert poll_seq("m") == "m"

    # PulseAudio sample spec parser & CaptureStream propagation
    assert audio_backends._parse_pulse_sample_spec("s16le 2ch 44100Hz") == (2, 44100)
    assert audio_backends._parse_pulse_sample_spec("float32le 1ch 48000Hz") == (1, 48000)
    assert audio_backends._parse_pulse_sample_spec("invalid") == (1, 48000)

    fake_pactl = (
        "0\tOpenSL_ES_source\tmodule-sles-source.c\ts16le 2ch 44100Hz\tRUNNING\n"
    )
    with mock.patch("shutil.which", side_effect=lambda name: "/usr/bin/pactl" if name == "pactl" else None), \
         mock.patch.object(audio_backends, "_ensure_pulse_daemon", return_value=(True, "ok")), \
         mock.patch.object(audio_backends, "_run_quick", return_value=(0, fake_pactl, "")):
        devs = audio_backends._list_pulse_sources()
        assert len(devs) == 1
        assert devs[0].default_rate == 44100 and devs[0].channels == 2


def test_termux_api_startup_timeout_and_stale_temp_sweep():
    with tempfile.TemporaryDirectory() as tmp:
        old_amr = os.path.join(tmp, "phonemic_mic_old.amr")
        fresh_amr = os.path.join(tmp, "phonemic_mic_fresh.amr")
        other = os.path.join(tmp, "unrelated.txt")
        for p in (old_amr, fresh_amr, other):
            with open(p, "wb") as f:
                f.write(b"x")
        stale_ts = time.time() - 180.0
        os.utime(old_amr, (stale_ts, stale_ts))
        audio_backends._sweep_stale_termux_api_temps([tmp], max_age_sec=60.0)
        assert not os.path.exists(old_amr)
        assert os.path.exists(fresh_amr)
        assert os.path.exists(other)

    # MicStreamer applies capture.startup_timeout (4.5s) on first read, then 1.5s steady-state
    observed_timeouts = []

    class _SlowFirstCapture(_FakeCapture):
        def __init__(self, rate, channels):
            super().__init__(rate, channels, backend_name="termux-api")
            self.startup_timeout = 4.5

        def read_frame(self, timeout=1.5):
            observed_timeouts.append(timeout)
            return super().read_frame(timeout=timeout)

    udp_srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp_srv.bind(("127.0.0.1", 0))
    udp_port = udp_srv.getsockname()[1]
    cfg = streamer.StreamConfig(
        host="127.0.0.1",
        port=udp_port,
        transport="udp",
        sample_rate=48000,
        channels=1,
        wakelock=False,
    )
    st = streamer.MicStreamer(cfg, capture_factory=lambda **kw: _SlowFirstCapture(kw["rate"], kw["channels"]))
    st.start()
    try:
        deadline = time.monotonic() + 2.0
        while len(observed_timeouts) < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(observed_timeouts) >= 2
        assert observed_timeouts[0] >= 4.0, observed_timeouts
        assert observed_timeouts[1] == 1.5, observed_timeouts
    finally:
        st.stop()
        udp_srv.close()


def test_self_updater_release_and_git_modes():
    assert updater.is_newer_version("v1.4.5", "1.4.4")
    assert updater.is_newer_version("1.5.0", "1.4.9")
    assert not updater.is_newer_version("v1.4.4", "1.4.4")
    assert not updater.is_newer_version("1.4.3", "1.4.4")
    assert updater.is_newer_version("1.5.0", "1.5.0-rc1")
    assert not updater.is_newer_version("1.5.0-rc1", "1.5.0")
    assert updater.normalize_repo_slug("https://github.com/A-Taha28/PhoneMic.git") == "A-Taha28/PhoneMic"

    with tempfile.TemporaryDirectory() as tmp:
        tmp_p = Path(tmp)
        install_dir = tmp_p / "PhoneMic-Termux-CLI"
        pkg_dir = install_dir / "phonemic_tx"
        pkg_dir.mkdir(parents=True)
        (install_dir / "phonemic").write_text("#!/usr/bin/env python3\n# old\n", encoding="utf-8")
        (pkg_dir / "__init__.py").write_text('VERSION = "1.4.4"\n', encoding="utf-8")

        prefix_dir = tmp_p / "usr"
        (prefix_dir / "bin").mkdir(parents=True)

        # Build a release tarball containing v1.4.5
        src_bundle = tmp_p / "src" / "PhoneMic-Termux-CLI"
        (src_bundle / "phonemic_tx").mkdir(parents=True)
        (src_bundle / "phonemic").write_text("#!/usr/bin/env python3\n# v1.4.5\n", encoding="utf-8")
        (src_bundle / "phonemic_termux.py").write_text("# compat\n", encoding="utf-8")
        (src_bundle / "setup_termux.sh").write_text("#!/usr/bin/env bash\n", encoding="utf-8")
        (src_bundle / "README.md").write_text("# updated\n", encoding="utf-8")
        (src_bundle / "phonemic_tx" / "__init__.py").write_text('VERSION = "1.4.5"\n', encoding="utf-8")

        tar_path = tmp_p / "PhoneMic-Termux-CLI.tar.gz"
        with tarfile.open(tar_path, "w:gz") as tf:
            tf.add(src_bundle, arcname="PhoneMic-Termux-CLI")
        tar_bytes = tar_path.read_bytes()

        release_json = json.dumps({
            "tag_name": "v1.4.5",
            "name": "PhoneMic v1.4.5",
            "html_url": "https://github.com/A-Taha28/PhoneMic/releases/tag/v1.4.5",
            "assets": [
                {
                    "name": "PhoneMic-Termux-CLI.tar.gz",
                    "browser_download_url": "https://github.com/A-Taha28/PhoneMic/releases/download/v1.4.5/PhoneMic-Termux-CLI.tar.gz",
                }
            ],
        }).encode("utf-8")

        class _FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        def fake_urlopen(req, timeout=10.0):  # noqa: ARG001
            url = getattr(req, "full_url", str(req))
            if "api.github.com" in url:
                return _FakeResp(release_json)
            return _FakeResp(tar_bytes)

        with mock.patch.object(updater, "VERSION", "1.4.4"), \
             mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            # 1) --check does not modify files
            chk, res = updater.perform_update(
                check_only=True,
                repo="A-Taha28/PhoneMic",
                method="release",
                install_dir=install_dir,
                prefix_dir=prefix_dir,
            )
            assert chk.update_available and chk.latest_version == "1.4.5"
            assert res is None
            assert 'VERSION = "1.4.4"' in (pkg_dir / "__init__.py").read_text(encoding="utf-8")

            # 2) Confirmed update installs new files & refreshes $PREFIX/bin wrappers
            chk2, res2 = updater.perform_update(
                auto_yes=True,
                repo="A-Taha28/PhoneMic",
                method="release",
                install_dir=install_dir,
                prefix_dir=prefix_dir,
            )
            assert chk2.update_available
            assert res2 is not None and res2.updated and res2.new_version == "1.4.5"
            assert 'VERSION = "1.4.5"' in (pkg_dir / "__init__.py").read_text(encoding="utf-8")
            assert "# v1.4.5" in (install_dir / "phonemic").read_text(encoding="utf-8")
            wrapper = prefix_dir / "bin" / "phonemic"
            assert wrapper.is_file() and str(install_dir / "phonemic") in wrapper.read_text(encoding="utf-8")

        # 3) Path traversal archive must be blocked
        bad_tar = tmp_p / "evil.tar.gz"
        with tarfile.open(bad_tar, "w:gz") as tf:
            info = tarfile.TarInfo("../evil.py")
            data = b"print(1)"
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        try:
            updater._safe_extract_tar_gz(bad_tar, tmp_p / "out")
            raise AssertionError("Expected traversal tar entry to be rejected")
        except updater.UpdateError:
            pass

        # 4) CLI `phonemic update --check --json` works cleanly
        buf = io.StringIO()
        fake_check = updater.UpdateCheckResult(
            repo="A-Taha28/PhoneMic",
            current_version="1.4.4",
            latest_version="1.4.6",
            update_available=True,
            install_dir=str(install_dir),
            install_mode="release",
            release=updater.ReleaseInfo(
                tag_name="v1.4.6",
                version="1.4.6",
                name="PhoneMic v1.4.6",
                html_url="https://github.com/A-Taha28/PhoneMic/releases/tag/v1.4.6",
                asset_name="PhoneMic-Termux-CLI.tar.gz",
                download_url="https://example.invalid/asset.tar.gz",
            ),
        )
        with mock.patch.object(cli, "perform_update", return_value=(fake_check, None)), \
             redirect_stdout(buf):
            assert cli.main(["update", "--check", "--json"]) == 0
        cli_payload = json.loads(buf.getvalue())
        assert cli_payload["ok"] is True
        assert cli_payload["check"]["latest_version"] == "1.4.6"

        # 5) Git update refuses dirty repo without --force, succeeds when clean
        dirty_proc = mock.Mock(returncode=0, stdout=" M phonemic_tx/cli.py\n", stderr="")
        with mock.patch("subprocess.run", return_value=dirty_proc):
            try:
                updater.apply_git_update(install_dir, install_dir, force=False, prefix_dir=prefix_dir)
                raise AssertionError("Expected dirty git checkout to raise UpdateError")
            except updater.UpdateError:
                pass

        git_responses = [
            mock.Mock(returncode=0, stdout="", stderr=""),           # git status --porcelain
            mock.Mock(returncode=0, stdout="aaa111\n", stderr=""),   # rev-parse HEAD before
            mock.Mock(returncode=0, stdout="Updating aaa..bbb\n", stderr=""),  # git pull --ff-only
            mock.Mock(returncode=0, stdout="bbb222\n", stderr=""),   # rev-parse HEAD after
        ]
        with mock.patch("subprocess.run", side_effect=git_responses):
            changed, ver, detail = updater.apply_git_update(
                install_dir, install_dir, force=False, prefix_dir=prefix_dir
            )
            assert changed is True and ver == "1.4.5" and "Updating" in detail

        # 6) A10: Host allowlist, redirect validation, size limit, and tarfile filter='data' fallback
        for bad_url in (
            "https://evil.example.com/PhoneMic.tar.gz",
            "http://github.com/A-Taha28/PhoneMic/releases/download/v1.4.5/PhoneMic-Termux-CLI.tar.gz",
        ):
            try:
                updater.apply_tarball_update(install_dir, bad_url, prefix_dir=prefix_dir)
                raise AssertionError(f"Expected untrusted URL {bad_url!r} to be rejected")
            except updater.UpdateError:
                pass

        for good_url in (
            "https://github.com/A-Taha28/PhoneMic/releases/download/v1.4.5/PhoneMic-Termux-CLI.tar.gz",
            "https://objects.githubusercontent.com/github-production-release-asset/1234",
            "https://release-assets.githubusercontent.com/github-production-release-asset/1234",
        ):
            assert updater._validate_download_url(good_url) == good_url

        redir = updater._ValidatedRedirectHandler()
        orig_req = updater.urllib.request.Request("https://github.com/A-Taha28/PhoneMic/releases/download/v1.4.5/a.tar.gz")
        try:
            redir.redirect_request(orig_req, None, 302, "Found", {}, "https://evil.example.com/evil.tar.gz")
            raise AssertionError("Expected disallowed redirect target to raise UpdateError")
        except updater.UpdateError:
            pass
        assert redir.redirect_request(
            orig_req, None, 302, "Found", {}, "https://release-assets.githubusercontent.com/asset.tar.gz"
        ) is not None

        # Download size cap enforced on streamed bytes
        with mock.patch("urllib.request.urlopen", return_value=_FakeResp(tar_bytes)):
            try:
                updater.apply_tarball_update(
                    install_dir,
                    "https://github.com/A-Taha28/PhoneMic/releases/download/v1.4.5/PhoneMic-Termux-CLI.tar.gz",
                    prefix_dir=prefix_dir,
                    max_bytes=16,
                )
                raise AssertionError("Expected oversized download to be rejected")
            except updater.UpdateError as exc:
                assert "maximum allowed size" in str(exc)

        # Graceful fallback when extractall does not accept filter='data'
        fallback_dir = tmp_p / "out_fallback"
        fallback_dir.mkdir()
        orig_extractall = tarfile.TarFile.extractall
        calls = []

        def compat_extractall(self, path=".", members=None, **kw):
            calls.append(dict(kw))
            if "filter" in kw:
                raise TypeError("unexpected keyword argument 'filter'")
            return orig_extractall(self, path, members=members)

        with mock.patch.object(tarfile.TarFile, "extractall", compat_extractall):
            updater._safe_extract_tar_gz(tar_path, fallback_dir)
        assert len(calls) == 2 and calls[0].get("filter") == "data" and "filter" not in calls[1]
        assert (fallback_dir / "PhoneMic-Termux-CLI" / "phonemic").is_file()


def test_voicechat_rooms():
    # 1) Parser recognizes both `voicechat` and `vc` (real-time only, no --mode flag)
    parser = cli.build_parser()
    ns1 = parser.parse_args(cli._normalize_argv(["voicechat", "--create", "--room", "squad"]))
    ns2 = parser.parse_args(cli._normalize_argv(["vc", "--join", "--room", "squad", "--password", "pw"]))
    assert ns1.command == "voicechat" and ns1.create and ns1.room == "squad"
    assert not hasattr(ns1, "mode")
    assert ns2.command == "vc" and ns2.join and ns2.password == "pw"

    # 2) Interactive wizard prompts Make/Join -> Nickname -> Room & Password (optional for host)
    make_inputs = iter(["1", "Taha", "field-ops"])
    role, room, pwd, nick = voicechat_tui.prompt_voicechat_setup(
        color=False,
        input_fn=lambda _p="": next(make_inputs),
        password_fn=lambda _p="": "",  # optional blank password when creating
        print_fn=lambda *_a, **_kw: None,
    )
    assert (role, room, pwd, nick) == ("host", "field-ops", "", "Taha")

    join_inputs = iter(["2", "Ali", "squad"])
    with mock.patch.object(voicechat_tui, "discover_rooms", return_value=[]):
        role2, room2, pwd2, nick2 = voicechat_tui.prompt_voicechat_setup(
            color=False,
            input_fn=lambda _p="": next(join_inputs),
            password_fn=lambda _p="": "secret123",
            print_fn=lambda *_a, **_kw: None,
        )
    assert (role2, room2, pwd2, nick2) == ("client", "squad", "secret123", "Ali")

    # 3) Multi-speaker PCM16 mixer + soft headroom limiting (prevents clipping crackle)
    f1 = struct.pack("<4h", 10000, -10000, 30000, -30000)
    f2 = struct.pack("<4h", 5000, -5000, 10000, -10000)
    mixed_bytes, mixed_db = vc_protocol.mix_pcm16_frames([f1, f2], volume=1.0)
    mixed_vals = struct.unpack("<4h", mixed_bytes)
    assert mixed_vals[2] == 32767 and mixed_vals[3] == -32767
    assert mixed_vals[0] > 10000 and mixed_vals[1] < -10000
    assert mixed_db > -6.0

    # 4) Find a free UDP port for full 3-peer real-time voice chat loopback test
    probe_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe_sock.bind(("127.0.0.1", 0))
    vc_port = probe_sock.getsockname()[1]
    probe_sock.close()

    class _FakePlayback:
        def __init__(self):
            self.backend_name = "fake-pacat"
            self.note = ""
            self.writes = []

        def write(self, pcm16):
            self.writes.append(pcm16)
            return True

        def close(self):
            pass

    host_play = _FakePlayback()
    peer_a_play = _FakePlayback()
    peer_b_play = _FakePlayback()

    host_cfg = voicechat.VoiceChatConfig(
        role="host",
        room_name="squad",
        password="secret",
        nickname="HostPhone",
        device_model="Pixel 8",
        port=vc_port,
        wakelock=False,
    )
    host_sess = voicechat.VoiceChatSession(
        host_cfg,
        capture_factory=lambda **kw: _FakeCapture(rate=16000, channels=1, amplitude=0),
        playback_factory=lambda **kw: host_play,
    )
    host_sess.start()
    try:
        # Wrong password rejected cleanly
        bad_pw_sess = voicechat.VoiceChatSession(
            voicechat.VoiceChatConfig(
                role="client",
                room_name="squad",
                password="wrong",
                nickname="Intruder",
                host="127.0.0.1",
                port=vc_port,
                wakelock=False,
                discover_timeout=0.9,
            ),
            capture_factory=lambda **kw: _FakeCapture(rate=16000, channels=1, amplitude=0),
            playback_factory=lambda **kw: _FakePlayback(),
        )
        try:
            bad_pw_sess.start()
            raise AssertionError("Expected wrong password to raise RoomJoinError")
        except vc_protocol.RoomJoinError as exc:
            assert "password" in str(exc).lower()

        # Wrong room name rejected cleanly
        bad_room_sess = voicechat.VoiceChatSession(
            voicechat.VoiceChatConfig(
                role="client",
                room_name="other-room",
                password="secret",
                nickname="Lost",
                host="127.0.0.1",
                port=vc_port,
                wakelock=False,
                discover_timeout=0.9,
            ),
            capture_factory=lambda **kw: _FakeCapture(rate=16000, channels=1, amplitude=0),
            playback_factory=lambda **kw: _FakePlayback(),
        )
        try:
            bad_room_sess.start()
            raise AssertionError("Expected wrong room name to raise RoomJoinError")
        except vc_protocol.RoomJoinError:
            pass

        # Valid Peer A and Peer B join real-time voice chat
        peer_a = voicechat.VoiceChatSession(
            voicechat.VoiceChatConfig(
                role="client",
                room_name="squad",
                password="secret",
                nickname="Ali",
                device_model="Galaxy S23",
                host="127.0.0.1",
                port=vc_port,
                wakelock=False,
                discover_timeout=1.0,
            ),
            capture_factory=lambda **kw: _FakeCapture(rate=16000, channels=1, amplitude=0),
            playback_factory=lambda **kw: peer_a_play,
        )
        peer_b = voicechat.VoiceChatSession(
            voicechat.VoiceChatConfig(
                role="client",
                room_name="squad",
                password="secret",
                nickname="Sara",
                device_model="Samsung A10s",
                host="127.0.0.1",
                port=vc_port,
                wakelock=False,
                discover_timeout=1.0,
            ),
            capture_factory=lambda **kw: _FakeCapture(rate=16000, channels=1, amplitude=9000),
            playback_factory=lambda **kw: peer_b_play,
        )
        peer_a.start()
        peer_b.start()
        try:
            # Verify mic mute/unmute toggle in voice chat works cleanly
            assert peer_a.snapshot().talking is True
            assert peer_a.toggle_mute() is True
            assert peer_a.snapshot().talking is False
            assert peer_a.toggle_mute() is False
            assert peer_a.snapshot().talking is True

            # Peer B open-mic audio relays to Host & Peer A (20ms = 640 byte writes)
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline:
                snap_a = peer_a.snapshot()
                snap_h = host_sess.snapshot()
                if (
                    len(snap_a.peers) == 3
                    and snap_h.active_speaker_name == "Sara"
                    and len(peer_a_play.writes) >= 1
                    and len(host_play.writes) >= 1
                ):
                    break
                time.sleep(0.02)

            snap_h = host_sess.snapshot()
            snap_a = peer_a.snapshot()
            assert len(snap_h.peers) == 3, [p.nickname for p in snap_h.peers]
            assert len(snap_a.peers) == 3, [p.nickname for p in snap_a.peers]
            assert snap_h.active_speaker_name == "Sara"
            assert all(p.platform in ("termux", "linux", "windows", "android") for p in snap_h.peers)
            assert all(p.platform in ("termux", "linux", "windows", "android") for p in snap_a.peers)
            hits = vc_protocol.discover_rooms(port=vc_port, timeout=0.6, explicit_host="127.0.0.1")
            assert len(hits) == 1 and hits[0].host_platform in ("termux", "linux", "windows", "android")
            assert len(peer_a_play.writes) >= 1 and len(peer_a_play.writes[0]) == vc_protocol.VC_FRAME_BYTES * 2
            assert len(host_play.writes) >= 1 and len(host_play.writes[0]) == vc_protocol.VC_FRAME_BYTES * 2

            rendered = voicechat_tui.render_vc_dashboard(snap_h, show_info=True, width=96, height=34, color=False)
            assert "#squad" in rendered
            assert "HostPhone" in rendered and "Ali" in rendered and "Sara" in rendered
            assert "Active: Sara" in rendered
        finally:
            peer_b.stop()
            peer_a.stop()
    finally:
        host_sess.stop()


def test_voicechat_jitter_buffer_client_capture_recovery_and_flicker_free_tui():
    # 1) PeerJitterBuffer: prebuffers 8 frames (80ms), ramps first frame smoothly,
    #    conceals isolated gaps with mirrored boundary-matched waveform (no phase click)
    jb = vc_protocol.PeerJitterBuffer(prebuffer_frames=8, max_frames=26)
    ramp_wave = struct.pack(
        f"<{vc_protocol.VC_FRAME_SAMPLES}h",
        *[int(200 + i * 60) for i in range(vc_protocol.VC_FRAME_SAMPLES)],
    )
    t0 = 100.0
    for i in range(7):
        jb.push(ramp_wave, now=t0 + i * 0.01)
        assert jb.pop(now=t0 + i * 0.01) is None  # Still prebuffering <80ms
    jb.push(ramp_wave, now=t0 + 0.07)
    first = jb.pop(now=t0 + 0.07)
    assert first is not None and len(first) == vc_protocol.VC_FRAME_BYTES
    first_samples = struct.unpack(f"<{vc_protocol.VC_FRAME_SAMPLES}h", first)
    assert first_samples[0] == 0 and first_samples[24] > 0 and first_samples[-1] == 200 + 159 * 60
    for k in range(7):
        assert jb.pop(now=t0 + 0.08 + k * 0.01) == ramp_wave
    # Miss 1: reversed taper starts smoothly near last boundary sample (9740 * 0.78 = ~7597) and slopes down
    plc1 = jb.pop(now=t0 + 0.15)
    assert plc1 is not None
    plc1_s = struct.unpack(f"<{vc_protocol.VC_FRAME_SAMPLES}h", plc1)
    assert plc1_s[0] > plc1_s[-1] > 0
    # Miss 2: smoothly fades down to 0
    plc2 = jb.pop(now=t0 + 0.16)
    assert plc2 is not None and struct.unpack(f"<{vc_protocol.VC_FRAME_SAMPLES}h", plc2)[-1] == 0
    assert jb.pop(now=t0 + 0.17) is None
    assert jb.primed is False

    # 2) Client capture stall recovery in open-mic Voice Chat mode + playback auto-reopen
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe.bind(("127.0.0.1", 0))
    vc_port = probe.getsockname()[1]
    probe.close()

    class _MemPlayback:
        def __init__(self, fail_first_write: bool = False):
            self.backend_name = "fake-pacat"
            self.note = ""
            self.writes = []
            self.fail_first = fail_first_write

        def write(self, pcm16):
            if self.fail_first:
                self.fail_first = False
                return False
            self.writes.append(pcm16)
            return True

        def close(self):
            pass

    host_play_calls = [0]
    recovered_play = _MemPlayback(fail_first_write=False)

    def flaky_host_playback(**kw):  # noqa: ARG001
        host_play_calls[0] += 1
        if host_play_calls[0] == 1:
            return _MemPlayback(fail_first_write=True)
        return recovered_play

    client_play = _MemPlayback()
    host_sess = voicechat.VoiceChatSession(
        voicechat.VoiceChatConfig(role="host", room_name="recover", host="127.0.0.1", port=vc_port, wakelock=False),
        capture_factory=lambda **kw: _FakeCapture(rate=16000, channels=1, amplitude=0),
        playback_factory=flaky_host_playback,
    )
    cap_calls = [0]

    def flaky_client_capture(**kw):  # noqa: ARG001
        cap_calls[0] += 1
        if cap_calls[0] == 1:
            return _FakeCapture(rate=16000, channels=1, amplitude=0, fail_after=2, backend_name="pulse")
        return _FakeCapture(rate=16000, channels=1, amplitude=8500, backend_name="termux-api")

    client_sess = voicechat.VoiceChatSession(
        voicechat.VoiceChatConfig(
            role="client",
            room_name="recover",
            nickname="A10s",
            host="127.0.0.1",
            port=vc_port,
            wakelock=False,
            discover_timeout=0.9,
        ),
        capture_factory=flaky_client_capture,
        playback_factory=lambda **kw: client_play,
    )
    host_sess.start()
    try:
        client_sess.start()
        try:
            deadline = time.monotonic() + 3.5
            while time.monotonic() < deadline:
                snap_h = host_sess.snapshot()
                snap_c = client_sess.snapshot()
                if len(recovered_play.writes) >= 1 and snap_c.packets_tx >= 6 and snap_h.active_speaker_name == "A10s":
                    break
                time.sleep(0.02)
            assert cap_calls[0] >= 2, cap_calls
            assert host_play_calls[0] >= 2, host_play_calls
            snap_c = client_sess.snapshot()
            snap_h = host_sess.snapshot()
            assert snap_c.backend_name == "termux-api"
            assert snap_c.packets_tx >= 6 and snap_c.mic_db > -30.0
            assert len(recovered_play.writes) >= 1
            assert snap_h.active_speaker_name == "A10s"
        finally:
            client_sess.stop()
    finally:
        host_sess.stop()

    # 3) Dynamic layout fits width AND height cleanly across portrait/compact/landscape screens
    #    with zero wide emojis and zero overflow or truncation on key room fields.
    snap_dyn = vc_protocol.VoiceChatSnapshot(
        state="active",
        role="client",
        mode="voicechat",
        room_name="samsung-a10s-room",
        host_ip="192.168.43.1",
        port=5002,
        self_nickname="SamsungA10s",
        talking=True,
        backend_name="termux-api",
        playback_name="pulse (pacat)",
        status_message="Connected to 'samsung-a10s-room' (192.168.43.1)",
        peers=[
            vc_protocol.PeerInfo(peer_id=1, nickname="HostPhone", device_model="SM-J510F", ip="192.168.43.1", is_host=True, talking=True, active_speaker=True, level_db=-14.2),
            vc_protocol.PeerInfo(peer_id=2, nickname="SamsungA10s", device_model="SM-A107F", ip="192.168.43.112", is_self=True, talking=True, level_db=-22.0),
            vc_protocol.PeerInfo(peer_id=3, nickname="Pixel8", device_model="Pixel 8", ip="192.168.43.55", talking=True, level_db=-45.0),
        ],
        events=["Joined room 'samsung-a10s-room' (192.168.43.1)", "Output active (pulse (pacat))"],
    )
    for w, h in ((38, 16), (44, 21), (60, 24), (96, 34)):
        rendered = voicechat_tui.render_vc_dashboard(snap_dyn, show_info=True, width=w, height=h, color=False)
        out_lines = rendered.splitlines()
        assert len(out_lines) <= h, f"Height overflow at {w}x{h}: {len(out_lines)} > {h}\n{rendered}"
        for ln in out_lines:
            plain = tui._ANSI_RE.sub("", ln)
            assert len(plain) <= w, f"Width overflow at {w}x{h}: {len(plain)} > {w}: {plain!r}"
        assert "#samsung-a10s-room" in rendered
        assert "192.168.43.1:5002" in rendered
        assert "HostPhone" in rendered
        for wide_emoji in ("🔒", "🔓", "🎙", "🎧", "🔊", "🔇"):
            assert wide_emoji not in rendered

    # 4) Flicker-free TTY refresh: \033[2J appears once on entry; resize triggers clean redraw
    class _FakeTtyOut(io.StringIO):
        def isatty(self):
            return True

    class _FakeTtyIn(io.StringIO):
        def isatty(self):
            return True

    fake_out = _FakeTtyOut()
    key_seq = iter(["", " ", "", "q"])
    sizes = iter([
        os.terminal_size((44, 22)),
        os.terminal_size((44, 22)),
        os.terminal_size((58, 24)),
        os.terminal_size((58, 24)),
    ])

    class _FakeKeys:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def poll_key(self, timeout=0.08):  # noqa: ARG002
            time.sleep(0.13)
            return next(key_seq, "q")

    class _FakeSession:
        def __init__(self):
            self._stop_event = threading.Event()
            self._muted = False

        def toggle_mute(self):
            self._muted = not self._muted
            return self._muted

        def snapshot(self):
            return vc_protocol.VoiceChatSnapshot(
                state="active",
                role="client",
                mode="voicechat",
                room_name="room-1",
                host_ip="192.168.43.1",
                self_nickname="A10s",
                talking=not self._muted,
                muted=self._muted,
                peers=[],
            )

        def stop(self):
            self._stop_event.set()

    with mock.patch.object(sys, "stdout", fake_out), \
         mock.patch.object(sys, "stdin", _FakeTtyIn()), \
         mock.patch.object(voicechat_tui, "_RawKeyReader", _FakeKeys), \
         mock.patch("shutil.get_terminal_size", side_effect=lambda *a, **kw: next(sizes, os.terminal_size((58, 24)))):
        assert voicechat_tui.run_voicechat_tui(_FakeSession(), color=False) == 0

    # 5) CaptureStream.stderr_tail() must NEVER block on a live subprocess pipe when read_frame times out
    live_proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(5)"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    )
    try:
        st_cap = audio_backends.CaptureStream(
            "pulse",
            "live-stall-test",
            16000,
            1,
            proc=live_proc,
            startup_timeout=0.1,
        )
        t_start = time.monotonic()
        assert st_cap.read_frame(timeout=0.06) == b""
        tail = st_cap.stderr_tail()
        elapsed = time.monotonic() - t_start
        assert tail == "" and elapsed < 0.5, (tail, elapsed)
        st_cap.close()
    finally:
        if live_proc.poll() is None:
            live_proc.kill()
            live_proc.wait(timeout=1.0)

    tty_bytes = fake_out.getvalue()
    assert tty_bytes.count("\033[2J") == 1, tty_bytes.count("\033[2J")
    assert "\033[H" in tty_bytes and "\033[K" in tty_bytes


def test_discovery_prefers_genuine_and_last_ip_and_vc_csprng_token():
    # B2: Prefer genuine embedded==source_ip and last_ip over faster spoofed embedded reply
    replies = [
        (b"PMA1 1.4.4 10.99.99.99", ("192.168.1.99", 5001)),
        (b"PMA1 1.4.4 192.168.1.60", ("192.168.1.60", 5001)),
        (b"PMA1 1.4.4 192.168.1.50", ("192.168.1.50", 5001)),
    ]
    idx = [0]

    class _FakeSock:
        def setsockopt(self, *a):
            pass

        def settimeout(self, t):
            pass

        def sendto(self, *a):
            pass

        def close(self):
            pass

        def recvfrom(self, n):  # noqa: ARG002
            if idx[0] < len(replies):
                time.sleep(0.01)
                item = replies[idx[0]]
                idx[0] += 1
                return item
            raise socket.timeout()

    with mock.patch("socket.socket", return_value=_FakeSock()), \
         mock.patch.object(discovery, "get_local_interfaces", return_value=[]):
        hits = discovery.discover_receivers(
            port=5001,
            prefer_usb=False,
            timeout=0.6,
            sweep_subnets=False,
            last_ip="192.168.1.50",
        )
    assert [h.ip for h in hits] == ["192.168.1.50", "192.168.1.60", "192.168.1.99"], [h.ip for h in hits]

    # B1: Host room token is CSPRNG random (not derived from public room_id + room_name), and nonce cache is bounded
    s = voicechat.VoiceChatSession(
        voicechat.VoiceChatConfig(role="host", room_name="sec-b1", password="", nickname="Tmx", no_audio=True),
        capture_factory=lambda **kw: _FakeCapture(kw["rate"], kw["channels"]),
    )
    assert len(s._room_token) == 8
    assert s._room_token != vc_protocol.derive_room_token(s._room_id, "sec-b1", "")
    # Exercise bounded _client_nonces eviction
    t0 = time.monotonic()
    s._sock = mock.Mock()
    for i in range(250):
        s._handle_host_ctrl(vc_protocol.CTRL_DISCOVER, {"room_name": "sec-b1"}, (f"10.1.0.{i + 1}", 50000), t0 + i * 0.001)
    s._handle_host_ctrl(vc_protocol.CTRL_DISCOVER, {"room_name": "sec-b1"}, ("10.9.9.9", 50000), t0 + 1.0)
    for i in range(20):
        s._handle_host_ctrl(vc_protocol.CTRL_DISCOVER, {"room_name": "sec-b1"}, (f"10.2.0.{i + 1}", 50000), t0 + 2.0 + i * 0.001)
    assert "10.9.9.9" in s._client_nonces and len(s._client_nonces) <= 256
    s.stop()


def test_voicechat_c1_v2_auth_mac_replay_and_mixed_v1_compat():
    # KAT parity with Windows/Linux receiver and Android Kotlin
    mk = vc_protocol.derive_vc_master_key("room-kat", "pw-kat-123", "0123456789abcdef", 10000)
    assert mk.hex() == "88b40ac61edd6cde6455d147583cb5a1c78cd8676787226e9c7f050a0b567adb"
    assert vc_protocol.make_password_proof_v2(mk, "room-kat", "fedcba9876543210") == "c158638929b217f5c40188c9ca5dea68a25d3bac695b5cf8d5da65ab4ebe3300"
    tok = bytes.fromhex("a1b2c3d4e5f60708")
    sk = vc_protocol.derive_vc_session_key(mk, tok)
    assert sk.hex() == "e871476928a8cf7dc3a0fb63af8e9ef3c9aee193de2020f23e17dcc6a31600f6"
    pkt = vc_protocol.pack_vc_audio(tok, 42, 7, b"\x01\x02\x03\x04", session_key=sk)
    assert pkt[-16:].hex() == "afddab7c8894e1a71ea581eb71ca485b"
    assert vc_protocol.verify_vc_audio_mac(pkt, sk) is True
    assert vc_protocol.verify_vc_audio_mac(pkt[:-1] + bytes([pkt[-1] ^ 0xFF]), sk) is False
    assert vc_protocol.unpack_vc_audio(pkt)[6] == b"\x01\x02\x03\x04"

    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe.bind(("127.0.0.1", 0))
    vc_port = probe.getsockname()[1]
    probe.close()

    host_sess = voicechat.VoiceChatSession(
        voicechat.VoiceChatConfig(role="host", room_name="tmx-c1", password="tmx-secret", nickname="TmxHost", host="127.0.0.1", port=vc_port, wakelock=False, no_audio=True),
        capture_factory=lambda **kw: _FakeCapture(16000, 1, amplitude=0),
    )
    cli_sess = voicechat.VoiceChatSession(
        voicechat.VoiceChatConfig(role="client", room_name="tmx-c1", password="tmx-secret", nickname="TmxCli", host="127.0.0.1", port=vc_port, wakelock=False, discover_timeout=0.8, no_audio=True),
        capture_factory=lambda **kw: _FakeCapture(16000, 1, amplitude=6000),
    )
    host_sess.start()
    try:
        cli_sess.start()
        try:
            deadline = time.monotonic() + 2.0
            while len(host_sess.snapshot().peers) < 2 and time.monotonic() < deadline:
                time.sleep(0.02)
            assert len(host_sess.snapshot().peers) == 2
            cli_pid = cli_sess._self_peer_id
            assert cli_sess._client_proto_version == 2 and cli_sess._session_key
            tok_hex = host_sess._room_token.hex()

            # Signed PMVP updates nickname; tampered or stale cseq PMVP is dropped
            good_pkt = vc_protocol.sign_ctrl_payload(
                vc_protocol.CTRL_PEER_SYNC,
                {"room_token": tok_hex, "peer_id": cli_pid, "cseq": 200, "muted": False, "nickname": "VerifiedTmx"},
                cli_sess._session_key,
                vc_protocol.canonical_pmvp_client(tok_hex, cli_pid, 200, False, "VerifiedTmx"),
            )
            cli_sess._sock.sendto(good_pkt, ("127.0.0.1", vc_port))
            time.sleep(0.05)
            assert host_sess._peers[cli_pid].nickname == "VerifiedTmx"

            bad_pkt = vc_protocol.encode_ctrl_packet(
                vc_protocol.CTRL_PEER_SYNC,
                {"room_token": tok_hex, "peer_id": cli_pid, "cseq": 201, "muted": False, "nickname": "ForgedTmx", "auth": "ff" * 16},
            )
            replay_pkt = vc_protocol.sign_ctrl_payload(
                vc_protocol.CTRL_PEER_SYNC,
                {"room_token": tok_hex, "peer_id": cli_pid, "cseq": 199, "muted": False, "nickname": "ReplayedTmx"},
                cli_sess._session_key,
                vc_protocol.canonical_pmvp_client(tok_hex, cli_pid, 199, False, "ReplayedTmx"),
            )
            cli_sess._sock.sendto(bad_pkt, ("127.0.0.1", vc_port))
            cli_sess._sock.sendto(replay_pkt, ("127.0.0.1", vc_port))
            time.sleep(0.05)
            assert host_sess._peers[cli_pid].nickname == "VerifiedTmx"

            # Stale nonce consumed earlier cannot be reused (returns retry_auth=True, ok=False)
            raw_s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            raw_s.bind(("127.0.0.1", 0))
            raw_s.settimeout(0.8)
            try:
                stale_mk = vc_protocol.derive_vc_master_key("tmx-c1", "tmx-secret", host_sess._kdf_salt, vc_protocol.VC_KDF_ITERATIONS)
                stale_p2 = vc_protocol.make_password_proof_v2(stale_mk, "tmx-c1", "deadbeef00001111")
                raw_s.sendto(
                    vc_protocol.encode_ctrl_packet(vc_protocol.CTRL_JOIN, {
                        "v": 2, "room_name": "tmx-c1", "nonce": "deadbeef00001111",
                        "proof_v2": stale_p2, "peer_id": 8888, "nickname": "RetryTester",
                    }),
                    ("127.0.0.1", vc_port),
                )
                ack_raw, _ = raw_s.recvfrom(4096)
                parsed = vc_protocol.decode_ctrl_packet(ack_raw)
                assert parsed and parsed[0] == vc_protocol.CTRL_JOIN_ACK
                assert parsed[1]["ok"] is False and parsed[1].get("retry_auth") is True and parsed[1].get("nonce")
            finally:
                raw_s.close()
        finally:
            cli_sess.stop()
    finally:
        host_sess.stop()


def test_c2_pm05_stream_auth_and_signed_ctrl():
    key_hex = "00112233445566778899aabbccddeeff"
    key = protocol.decode_stream_key(key_hex)
    assert len(key) == 16

    # 1. KAT parity with Windows/Linux receiver and Android Kotlin
    pkt = protocol.build_packet_pm05(0x12345678, 7, 48000, 1, "pcm16", b"\x01\x02\x03\x04", key)
    assert pkt.hex() == "504d30351234567800000007010000000000bb80010203041751d4625e86897b8d0f0a8e649d9df4"
    c1 = protocol.pack_auth_ctrl_cmd(protocol.CMD_PAUSE, 42, key)
    c2 = protocol.pack_auth_ctrl_cmd(protocol.CMD_RESUME, 43, key)
    assert c1.hex() == "504d5032000000000000002af900be91b86010cfa3c7be304e22d35c"
    assert c2.hex() == "504d5232000000000000002b17ce5430aa4a5c5c4ff6895c29d0d433"
    assert protocol.verify_auth_ctrl_cmd(c1, key, 0) == (protocol.CMD_PAUSE_AUTH, 42)
    assert protocol.verify_auth_ctrl_cmd(c1, key, 42) is None
    assert protocol.verify_auth_ctrl_cmd(c2, key, 42) == (protocol.CMD_RESUME_AUTH, 43)

    # 2. Pairing URI parsing & wire_mode_label
    parsed = protocol.parse_target_uri(f"phonemic://192.168.1.50:5001?t=TCP&k={key_hex.upper()}")
    assert parsed.host == "192.168.1.50" and parsed.port == 5001 and parsed.transport == "tcp" and parsed.stream_key == key_hex
    assert protocol.wire_mode_label("udp", 48000, 1, "pcm16", key_hex) == "PM05"

    # 3. Config persistence for stream_key
    with tempfile.TemporaryDirectory() as tmp:
        cfg_path = os.path.join(tmp, "cfg.json")
        assert cli.main(["config", "set", "key", key_hex.upper(), "--config", cfg_path]) == 0
        assert config.ConfigStore(cfg_path).load()["stream_key"] == key_hex

    # 4. Live MicStreamer UDP PM05 + signed PMP2/PMR2 (unsigned PMP1 ignored when keyed)
    rx_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx_sock.bind(("127.0.0.1", 0))
    rx_sock.settimeout(1.0)
    rx_port = rx_sock.getsockname()[1]
    received = []

    def rx_loop():
        while len(received) < 3:
            try:
                data, peer = rx_sock.recvfrom(4096)
                received.append((data, peer))
            except OSError:
                break

    rx_t = threading.Thread(target=rx_loop, daemon=True)
    rx_t.start()

    st = streamer.MicStreamer(
        streamer.StreamConfig(
            host="127.0.0.1",
            port=rx_port,
            transport="udp",
            sample_rate=48000,
            channels=1,
            wakelock=False,
            stream_key=key_hex,
        ),
        capture_factory=lambda **kw: _FakeCapture(kw["rate"], kw["channels"]),
    )
    st.start()
    try:
        deadline = time.monotonic() + 2.0
        while not received and time.monotonic() < deadline:
            time.sleep(0.01)
        assert received, "Expected PM05 UDP packet"
        pkt0, cli_addr = received[0]
        assert pkt0[:4] == b"PM05" and len(pkt0) == 20 + 960 + 16
        assert st.snapshot().wire_mode == "PM05"

        # Unsigned PMP1 must be ignored when keyed
        rx_sock.sendto(b"PMP1", cli_addr)
        time.sleep(0.08)
        assert st.snapshot().muted is False

        # Signed PMP2 pauses; replay ignored; signed PMR2 resumes
        rx_sock.sendto(protocol.pack_auth_ctrl_cmd(protocol.CMD_PAUSE, 1, key), cli_addr)
        deadline = time.monotonic() + 1.0
        while not st.snapshot().muted and time.monotonic() < deadline:
            time.sleep(0.01)
        assert st.snapshot().muted is True and st.snapshot().remote_muted is True

        rx_sock.sendto(protocol.pack_auth_ctrl_cmd(protocol.CMD_RESUME, 1, key), cli_addr)
        time.sleep(0.08)
        assert st.snapshot().muted is True  # seq=1 replay rejected

        rx_sock.sendto(protocol.pack_auth_ctrl_cmd(protocol.CMD_RESUME, 2, key), cli_addr)
        deadline = time.monotonic() + 1.0
        while st.snapshot().muted and time.monotonic() < deadline:
            time.sleep(0.01)
        assert st.snapshot().muted is False
    finally:
        st.stop()
        rx_sock.close()
        rx_t.join(timeout=1.0)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("PASS", name)
