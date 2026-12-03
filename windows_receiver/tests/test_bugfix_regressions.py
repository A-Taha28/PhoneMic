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
    dsp_mod.FX_BASE = {"active_preset": "Default"}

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


if __name__ == "__main__":
    unittest.main()
