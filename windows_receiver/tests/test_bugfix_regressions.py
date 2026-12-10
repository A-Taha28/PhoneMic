"""Regression tests for PC GUI engine keepalive jitter/PLC accounting and frozen Windows console attachment.

Runs against real numpy when available, and in pure stdlib containers stubs only heavy DSP math (`phonemic.dsp`)
so real `phonemic.engine.Receiver`, `JitterBuffer`, `Stats`, and `phonemic_receiver` run natively.
"""
import io
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import _path  # noqa: F401


def _install_stubs_if_numpy_missing():
    try:
        import numpy  # noqa: F401
        return False
    except ImportError:
        pass

    class _FakeArray:
        def __init__(self, shape, dtype="float32", fill=0.0):
            if isinstance(shape, int):
                self.shape = (shape,)
            else:
                self.shape = tuple(shape)
            self.dtype = dtype
            n = self.shape[0] if len(self.shape) == 1 else self.shape[0] * self.shape[1]
            self._data = [fill] * max(0, n)

        def __len__(self):
            return self.shape[0]

        def __getitem__(self, idx):
            if isinstance(idx, slice):
                start, stop, step = idx.indices(len(self._data))
                vals = self._data[start:stop:step]
                out = _FakeArray(len(vals), self.dtype)
                out._data = list(vals)
                return out
            return self._data[idx]

        def __setitem__(self, idx, val):
            if isinstance(idx, slice):
                start, stop, step = idx.indices(len(self._data))
                if isinstance(val, _FakeArray):
                    self._data[start:stop:step] = val._data[: len(range(start, stop, step))]
                elif isinstance(val, (int, float)):
                    for i in range(start, stop, step):
                        self._data[i] = val
            else:
                self._data[idx] = val

        def fill(self, v):
            self._data = [v] * len(self._data)

        def copy(self):
            out = _FakeArray(self.shape, self.dtype)
            out._data = list(self._data)
            return out

        def astype(self, dtype, copy=True):
            return self.copy() if copy else self

        def __mul__(self, other):
            out = _FakeArray(self.shape, self.dtype)
            if isinstance(other, _FakeArray):
                out._data = [a * b for a, b in zip(self._data, other._data)]
            else:
                out._data = [x * float(other) for x in self._data]
            return out

        def __rmul__(self, other):
            return self.__mul__(other)

        def __add__(self, other):
            out = _FakeArray(self.shape, self.dtype)
            if isinstance(other, _FakeArray):
                out._data = [a + b for a, b in zip(self._data, other._data)]
            else:
                out._data = [a + float(other) for a in self._data]
            return out

        def __sub__(self, other):
            out = _FakeArray(self.shape, self.dtype)
            if isinstance(other, _FakeArray):
                out._data = [a - b for a, b in zip(self._data, other._data)]
            else:
                out._data = [a - float(other) for a in self._data]
            return out

        def __iadd__(self, other):
            if isinstance(other, _FakeArray):
                self._data = [a + b for a, b in zip(self._data, other._data)]
            else:
                self._data = [a + float(other) for a in self._data]
            return self

        def __imul__(self, other):
            if isinstance(other, _FakeArray):
                self._data = [a * b for a, b in zip(self._data, other._data)]
            else:
                self._data = [a * float(other) for a in self._data]
            return self

        def view(self, _dtype):
            return self

        def setflags(self, write=True):
            pass

        def tobytes(self):
            return b"\x00" * (len(self._data) * 2)

    def _fake_linspace(start, stop, num=50, dtype=float):
        n = int(num)
        out = _FakeArray(n, dtype, 0.0)
        if n == 1:
            out._data = [float(start)]
        elif n > 1:
            step = (float(stop) - float(start)) / float(n - 1)
            out._data = [float(start) + step * i for i in range(n)]
        return out

    np_mod = types.ModuleType("numpy")
    np_mod.ndarray = _FakeArray
    np_mod.float32 = float
    np_mod.int16 = int
    np_mod.int32 = int
    np_mod.int8 = int
    np_mod.uint8 = int
    np_mod.pi = 3.141592653589793
    np_mod.inf = float("inf")
    np_mod.nan = float("nan")
    np_mod.zeros = lambda shape, dtype=float: _FakeArray(shape, dtype, 0.0)
    np_mod.ones = lambda shape, dtype=float: _FakeArray(shape, dtype, 1.0)
    np_mod.empty = lambda shape, dtype=float: _FakeArray(shape, dtype, 0.0)
    np_mod.full = lambda shape, val, dtype=float: _FakeArray(shape, dtype, val)
    np_mod.linspace = _fake_linspace
    np_mod.arange = lambda *args, dtype=float: _FakeArray(int(args[1] - args[0]) if len(args) >= 2 else int(args[0]), dtype, 0.0)
    np_mod.interp = lambda x, xp, fp: _FakeArray(len(x), float, 0.0)
    np_mod.clip = lambda arr, lo, hi, out=None: out if out is not None else arr
    np_mod.nan_to_num = lambda arr, **kw: arr
    np_mod.max = lambda arr: max((abs(v) for v in getattr(arr, "_data", [0.0])), default=0.0)
    np_mod.abs = lambda arr: _FakeArray(getattr(arr, "shape", (1,)), float)
    np_mod.tanh = lambda arr: arr
    np_mod.dot = lambda a, b: sum(x * y for x, y in zip(getattr(a, "_data", []), getattr(b, "_data", [])))
    np_mod.argmax = lambda xs: max(range(len(xs)), key=lambda i: xs[i]) if xs else 0
    np_mod.log10 = lambda _x: -6.0
    np_mod.asarray = lambda x, dtype=None: x if isinstance(x, _FakeArray) else _FakeArray(len(x), dtype or float)
    np_mod.frombuffer = lambda buf, dtype=float: _FakeArray(max(1, len(buf) // 2), float, 0.0)
    sys.modules["numpy"] = np_mod

    # Minimal phonemic.dsp stub so real phonemic.engine loads cleanly without real numpy
    import phonemic  # noqa: F401
    dsp_mod = types.ModuleType("phonemic.dsp")
    dsp_mod.EQ_BANDS = 5
    dsp_mod.FX_BASE = {"active_preset": "Default"}
    dsp_mod.db_to_lin = lambda db: 10.0 ** (float(db) / 20.0)

    class _StubProcessor:
        def __init__(self, config=None, fs=48000):
            self.dsp_ms = 0.0
            self.level_peak = 0.0
            self.level_rms = 0.0
            self.level_db = -80.0
            self.clipped = False
            self.gain_reduction_db = 0.0
            self.deess_reduction_db = 0.0
            self.viz_active = False
            self.fx_bypass = False

        def process(self, block, bypass=False):
            return block

        def reset(self):
            pass

        def snapshot_viz(self):
            return None

    dsp_mod.AudioProcessor = _StubProcessor
    dsp_mod.migrate_fx_keys = lambda d: dict(d)
    dsp_mod.sanitize_fx = lambda d: dict(d)
    dsp_mod.sanitize_voice = lambda d: dict(d)
    sys.modules["phonemic.dsp"] = dsp_mod
    return True


_USED_STUB = _install_stubs_if_numpy_missing()

from phonemic.config import ConfigManager  # noqa: E402
from phonemic.const import FMT_PCM_8, FMT_PCM_16, FMT_PCM_24, FMT_PCM_FLOAT32  # noqa: E402
from phonemic import engine as engine_mod  # noqa: E402
import phonemic_receiver  # noqa: E402


class KeepaliveAndConsoleTests(unittest.TestCase):
    def test_is_digital_silence(self):
        self.assertTrue(engine_mod._is_digital_silence(b"\x00" * 960, FMT_PCM_16))
        self.assertTrue(engine_mod._is_digital_silence(b"\x80" * 480, FMT_PCM_8))
        self.assertTrue(engine_mod._is_digital_silence(b"\x00" * 1440, FMT_PCM_24))
        self.assertTrue(engine_mod._is_digital_silence(b"\x00" * 1920, FMT_PCM_FLOAT32))

        self.assertFalse(engine_mod._is_digital_silence(b"", FMT_PCM_16))
        self.assertFalse(engine_mod._is_digital_silence(b"\x00" * 479 + b"\x80", FMT_PCM_8))
        self.assertFalse(engine_mod._is_digital_silence(b"\x00\x01" + b"\x00" * 958, FMT_PCM_16))

    def test_muted_keepalives_preserve_zero_jitter_plc_and_underruns(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(os.path.join(tmp, "cfg.json"))
            cfg.data["network"]["beacon"] = False
            rx = engine_mod.Receiver(cfg, sd_module=None)
            rx.running = True
            try:
                addr = ("192.168.1.50", 51000)
                silence = b"\x00" * 960
                speech = b"\x00\x08" * 480

                t_fake = [100.0]
                orig_mono = engine_mod.time.monotonic
                engine_mod.time.monotonic = lambda: t_fake[0]
                try:
                    # 1. Normal steady 10ms speech packets seq 0..9
                    for seq in range(10):
                        t_fake[0] += 0.010
                        rx.on_packet(seq, speech, addr, "UDP", sample_rate=48000)
                    for _ in range(10):
                        rx._produce()
                    baseline_plc = rx.stats.plc_frames
                    baseline_underruns = rx.jb.underruns

                    # 2. User mutes mic -> pauses stream; phone sends sparse keepalive every 800ms
                    rx.paused = True
                    rx.jb.frames.clear()
                    rx.jb.idle = True

                    for seq in (10, 11, 12):
                        t_fake[0] += 0.800
                        rx.on_packet(seq, silence, addr, "UDP", sample_rate=48000)
                        for _ in range(5):
                            rx._produce()

                    self.assertEqual(rx.jb.next_seq, 13)

                    # 3. User unmutes -> resume packet seq 13 after another ~800ms pause, then steady 10ms speech
                    rx.paused = False
                    t_fake[0] += 0.800
                    rx.on_packet(13, speech, addr, "UDP", sample_rate=48000)
                    for seq in (14, 15, 16):
                        t_fake[0] += 0.010
                        rx.on_packet(seq, speech, addr, "UDP", sample_rate=48000)
                    rx.jb.buffering = False
                    rx._produce()
                finally:
                    engine_mod.time.monotonic = orig_mono

                self.assertEqual(rx.stats.lost, 0)
                self.assertEqual(rx.stats.plc_frames, baseline_plc)
                self.assertEqual(rx.jb.underruns, baseline_underruns)
                self.assertLess(rx.stats.jitter_ms, 2.0)
                self.assertEqual(rx.jb.next_seq, 14)
            finally:
                cfg.close()

    def test_windows_console_attachment_for_cli_flags_only(self):
        # GUI launch (no CLI flags) does not touch Windows console
        k32_gui = mock.Mock()
        self.assertFalse(
            phonemic_receiver._ensure_windows_console([], _is_win=True, _frozen=True, _k32=k32_gui)
        )
        k32_gui.AttachConsole.assert_not_called()
        k32_gui.AllocConsole.assert_not_called()

        # CLI flag attaches to parent console and binds None streams
        k32_attach = mock.Mock()
        k32_attach.AttachConsole.return_value = 1
        fake_stdout = io.StringIO()
        fake_stderr = io.StringIO()
        fake_stdin = io.StringIO()
        opened = []

        def fake_open(path, mode, encoding=None, buffering=1):
            opened.append((path, mode))
            if path == "CONIN$":
                return fake_stdin
            return fake_stdout if len(opened) == 1 else fake_stderr

        with mock.patch.object(phonemic_receiver.sys, "stdout", None), \
             mock.patch.object(phonemic_receiver.sys, "stderr", None), \
             mock.patch.object(phonemic_receiver.sys, "stdin", None):
            ok = phonemic_receiver._ensure_windows_console(
                ["--cli"],
                _is_win=True,
                _frozen=True,
                _k32=k32_attach,
                _open_fn=fake_open,
            )
            self.assertTrue(ok)
            k32_attach.AttachConsole.assert_called_once_with(-1)
            k32_attach.AllocConsole.assert_not_called()
            self.assertIs(phonemic_receiver.sys.stdout, fake_stdout)
            self.assertIs(phonemic_receiver.sys.stderr, fake_stderr)
            self.assertIs(phonemic_receiver.sys.stdin, fake_stdin)

        # If AttachConsole fails, AllocConsole is called
        k32_alloc = mock.Mock()
        k32_alloc.AttachConsole.return_value = 0
        k32_alloc.AllocConsole.return_value = 1
        ok2 = phonemic_receiver._ensure_windows_console(
            ["--version"],
            _is_win=True,
            _frozen=True,
            _k32=k32_alloc,
            _open_fn=lambda *a, **kw: io.StringIO(),
        )
        self.assertTrue(ok2)
        k32_alloc.AttachConsole.assert_called_once_with(-1)
        k32_alloc.AllocConsole.assert_called_once_with()

    def test_a6_tcp_per_ip_limit_8_different_ips_and_first_frame_timeout(self):
        import socket
        import struct
        import threading
        import time

        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(os.path.join(tmp, "cfg.json"))
            cfg.data["network"]["beacon"] = False
            rx = engine_mod.Receiver(cfg, sd_module=None)
            rx.running = True
            net = rx.net
            net.TCP_FIRST_FRAME_TIMEOUT_S = 0.6

            probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
            probe.close()

            net.port = port
            net.gen = 1
            t_tcp = threading.Thread(target=net._tcp_loop, args=(1,), daemon=True)
            t_tcp.start()
            try:
                deadline = time.monotonic() + 2.0
                while net.tcp_server is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertIsNotNone(net.tcp_server)

                # 1 & 2 phones from 127.0.0.1 connect and stay open with valid PM01 frames
                pm01_frame = b"PM01" + struct.pack(">I", 1) + (b"\x00\x02" * 480)
                c1 = socket.create_connection(("127.0.0.1", port), timeout=1.0)
                c2 = socket.create_connection(("127.0.0.1", port), timeout=1.0)
                c3 = socket.create_connection(("127.0.0.1", port), timeout=1.0)
                try:
                    for c in (c1, c2, c3):
                        c.sendall(pm01_frame)
                    time.sleep(0.15)
                    self.assertEqual(len(net._tcp_clients), 3)

                    # 4th simultaneous connection from same IP is rejected by per-IP cap (3)
                    c4 = socket.create_connection(("127.0.0.1", port), timeout=1.0)
                    try:
                        time.sleep(0.15)
                        self.assertEqual(len(net._tcp_clients), 3)
                    finally:
                        c4.close()
                finally:
                    for c in (c1, c2, c3):
                        c.close()

                deadline = time.monotonic() + 1.5
                while net._tcp_clients and time.monotonic() < deadline:
                    time.sleep(0.02)

                # Trickle attacker sending 1 byte repeatedly without valid frame is evicted after TCP_FIRST_FRAME_TIMEOUT_S
                trickle = socket.create_connection(("127.0.0.1", port), timeout=1.0)
                try:
                    t_end = time.monotonic() + 1.1
                    closed_by_server = False
                    while time.monotonic() < t_end:
                        try:
                            trickle.sendall(b"X")
                            trickle.settimeout(0.05)
                            try:
                                r = trickle.recv(16)
                                if r == b"":
                                    closed_by_server = True
                                    break
                            except socket.timeout:
                                pass
                        except OSError:
                            closed_by_server = True
                            break
                        time.sleep(0.15)
                    self.assertTrue(closed_by_server or len(net._tcp_clients) == 0)
                finally:
                    trickle.close()
            finally:
                net.stop()
                t_tcp.join(timeout=1.5)
                cfg.close()

        # Verify 8 different-IP phones all connect concurrently via _tcp_loop
        with tempfile.TemporaryDirectory() as tmp2:
            cfg2 = ConfigManager(os.path.join(tmp2, "cfg.json"))
            cfg2.data["network"]["beacon"] = False
            rx2 = engine_mod.Receiver(cfg2, sd_module=None)
            rx2.running = True
            net2 = rx2.net
            listener2 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener2.bind(("127.0.0.1", 0))
            listener2.listen(16)
            lport2 = listener2.getsockname()[1]
            pairs = []
            for _ in range(8):
                cs = socket.create_connection(("127.0.0.1", lport2), timeout=1.0)
                ss, _ = listener2.accept()
                pairs.append((ss, cs))
            listener2.close()
            accept_items = [(pairs[i][0], (f"10.0.0.{i + 1}", 50000 + i)) for i in range(8)]
            idx = [0]

            class _FakeSrv:
                def setsockopt(self, *a): pass
                def bind(self, *a): pass
                def listen(self, *a): pass
                def settimeout(self, *a): pass
                def close(self): pass
                def accept(self):
                    if idx[0] < len(accept_items):
                        item = accept_items[idx[0]]
                        idx[0] += 1
                        return item
                    time.sleep(0.05)
                    raise socket.timeout()

            orig_make = net2._make_socket
            net2._make_socket = lambda kind: _FakeSrv() if kind == socket.SOCK_STREAM else orig_make(kind)
            net2.gen = 1
            net2.port = 5001
            t_loop = threading.Thread(target=net2._tcp_loop, args=(1,), daemon=True)
            t_loop.start()
            try:
                deadline = time.monotonic() + 2.0
                while idx[0] < 8 and time.monotonic() < deadline:
                    time.sleep(0.01)
                pm01_frame = b"PM01" + struct.pack(">I", 1) + (b"\x00\x02" * 480)
                for _, client_sock in pairs:
                    client_sock.sendall(pm01_frame)
                time.sleep(0.15)
                self.assertEqual(len(net2._tcp_clients), 8)
            finally:
                net2.stop()
                t_loop.join(timeout=1.5)
                for a_s, b_s in pairs:
                    for s in (a_s, b_s):
                        try:
                            s.close()
                        except OSError:
                            pass
                cfg2.close()

    def test_a7_primary_only_client_format_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(os.path.join(tmp, "cfg.json"))
            cfg.data["network"]["beacon"] = False
            cfg.data["network"]["lock_client"] = False
            rx = engine_mod.Receiver(cfg, sd_module=None)
            rx.running = True
            try:
                p1 = ("192.168.1.10", 50001)
                p2 = ("192.168.1.20", 50002)
                rx.on_packet(1, b"\x00" * 960, p1, "UDP", sample_rate=48000, channels=1, fmt_code=FMT_PCM_16)
                rx.on_packet(1, b"\x00" * 960, p2, "UDP", sample_rate=16000, channels=2, fmt_code=FMT_PCM_24)
                # Primary metadata stays pinned to phone 1
                self.assertEqual(rx.client_sample_rate, 48000)
                self.assertEqual(rx.client_channels, 1)
                self.assertEqual(rx.client_fmt_code, FMT_PCM_16)
                self.assertEqual(rx.client_streams[p2].sample_rate, 16000)
                self.assertEqual(rx.client_streams[p2].channels, 2)
                self.assertEqual(rx.client_streams[p2].fmt_code, FMT_PCM_24)

                # With lock_client=True, rejected packet from p3 must not overwrite rate
                cfg.data["network"]["lock_client"] = True
                rx.on_packet(1, b"\x00" * 960, ("192.168.1.30", 50003), "UDP", sample_rate=8000, channels=2, fmt_code=FMT_PCM_8)
                self.assertEqual(rx.client_sample_rate, 48000)
                self.assertEqual(rx.client_channels, 1)
                self.assertEqual(rx.client_fmt_code, FMT_PCM_16)
            finally:
                cfg.close()

    def test_a8_no_so_reuseaddr_on_posix_udp_socket(self):
        import socket
        import time

        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(os.path.join(tmp, "cfg.json"))
            cfg.data["network"]["beacon"] = False
            rx1 = engine_mod.Receiver(cfg, sd_module=None)
            rx2 = engine_mod.Receiver(cfg, sd_module=None)
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            probe.bind(("0.0.0.0", 0))
            port = probe.getsockname()[1]
            probe.close()
            try:
                tcp_sock = rx1.net._make_socket(socket.SOCK_STREAM)
                try:
                    self.assertNotEqual(tcp_sock.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR), 0)
                finally:
                    tcp_sock.close()

                rx1.net.start(port)
                deadline = time.monotonic() + 2.0
                while rx1.net.udp is None and not rx1.net.udp_error and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(rx1.net.udp_error, "")

                rx2.net.start(port)
                deadline = time.monotonic() + 2.0
                while not rx2.net.udp_error and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertIn(f"UDP port {port} unavailable:", rx2.net.udp_error)
            finally:
                rx2.net.stop()
                rx1.net.stop()
                cfg.close()

    def test_c2_pm05_receiver_udp_tcp_auth_and_config(self):
        import socket
        import struct
        import threading
        import time
        from phonemic import settings_meta as sm
        from phonemic.bindings import SettingsBinder
        from phonemic.const import CMD_PAUSE, CMD_PAUSE_AUTH, FMT_PCM_16
        from phonemic.wire import decode_stream_key, pack_pm05_packet, verify_auth_cmd

        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(os.path.join(tmp, "c2_cfg.json"))
            cfg.data["network"]["beacon"] = False
            cfg.data["network"]["lock_client"] = False

            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
            probe.close()

            cfg.data["network"]["port"] = port
            rx = engine_mod.Receiver(cfg, sd_module=None)
            # Enabling require_auth via SettingsBinder auto-generates a 32-hex CSPRNG stream_key
            binder = SettingsBinder(rx)
            binder.set(sm.BY_KEY["network.require_auth"], True)
            key_hex = cfg.data["network"]["stream_key"]
            key_bytes = decode_stream_key(key_hex)
            self.assertEqual(len(key_hex), 32)
            self.assertEqual(len(key_bytes), 16)

            rx.running = True
            rx.net.port = port
            rx.net.start(port)
            time.sleep(0.2)

            usock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            usock.settimeout(1.5)
            try:
                # 1. Discovery probe still responds with PMA1 without leaking stream_key
                usock.sendto(b"PM_DISCOVER", ("127.0.0.1", port))
                disc_rep, _ = usock.recvfrom(256)
                self.assertTrue(disc_rep.startswith(b"PMA1 "))
                self.assertNotIn(key_hex.encode("ascii"), disc_rep)

                # 2. Unauthenticated PM01 UDP packet is rejected when require_auth=True
                pcm = b"\x01\x02" * 480
                usock.sendto(b"PM01" + struct.pack(">I", 0) + pcm, ("127.0.0.1", port))
                time.sleep(0.08)
                self.assertEqual(rx.stats.packets, 0)
                self.assertEqual(len(rx.client_streams), 0)

                # 3. Authenticated PM05 UDP packet is accepted, replay is dropped
                pkt0 = pack_pm05_packet(0x55667788, 0, 48000, 1, FMT_PCM_16, pcm, key_bytes)
                usock.sendto(pkt0, ("127.0.0.1", port))
                deadline = time.monotonic() + 1.5
                while rx.stats.packets < 1 and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(rx.stats.packets, 1)
                # Replay of seq 0 in same epoch must be dropped
                usock.sendto(pkt0, ("127.0.0.1", port))
                time.sleep(0.08)
                self.assertEqual(rx.stats.packets, 1)

                # 4. send_control sends signed 28-byte PMP2 to authenticated UDP client
                u_addr = ("127.0.0.1", usock.getsockname()[1])
                self.assertTrue(rx.net.send_control(CMD_PAUSE, u_addr, "UDP"))
                ctrl_pkt, _ = usock.recvfrom(64)
                self.assertEqual(verify_auth_cmd(ctrl_pkt, key_bytes, 0), (CMD_PAUSE_AUTH, 1))

                # 5. TCP: unauthenticated PM01 rejected, valid PM05 accepted + signed PMP2 sent
                t_bad = socket.create_connection(("127.0.0.1", port), timeout=1.5)
                try:
                    t_bad.sendall(b"PM01" + struct.pack(">I", 0) + pcm)
                    time.sleep(0.1)
                    self.assertEqual(rx.stats.packets, 1)
                finally:
                    t_bad.close()

                t_good = socket.create_connection(("127.0.0.1", port), timeout=1.5)
                t_good.settimeout(1.5)
                try:
                    t_pkt = pack_pm05_packet(0x99AABBCC, 0, 48000, 1, FMT_PCM_16, pcm, key_bytes)
                    t_good.sendall(t_pkt)
                    deadline = time.monotonic() + 1.5
                    while rx.stats.packets < 2 and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertEqual(rx.stats.packets, 2)
                    tcp_addr = next(a for a in rx.client_streams if a != u_addr)
                    self.assertTrue(rx.net.send_control(CMD_PAUSE, tcp_addr, "TCP"))
                    tcp_ctrl = t_good.recv(64)
                    self.assertEqual(verify_auth_cmd(tcp_ctrl, key_bytes, 1), (CMD_PAUSE_AUTH, 2))
                finally:
                    t_good.close()
            finally:
                usock.close()
                rx.net.stop()
                cfg.close()


if __name__ == "__main__":
    unittest.main()
