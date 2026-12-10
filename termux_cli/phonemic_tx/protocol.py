"""Pure-Python PhoneMic wire protocol framing, PCM conversion, and frame metering.

Implements full wire parity with PhoneMic Android & PC Receiver:
  * Legacy UDP: 'PM01' (48 kHz), 'PM02' (24 kHz), 'PM03' (16 kHz) + u32 seq + 16-bit LE mono PCM
  * Extended 'PM04' (UDP & framed TCP): 16B header (>4sIIBBH) + PCM payload
  * Raw TCP: unframed 16-bit LE mono PCM (48k/24k/16k)
  * Control tokens: 'PMP1' (pause/mute), 'PMR1' (resume/unmute)
  * Discovery tokens: 'PMD0' / 'PM_DISCOVER' -> 'PMA1 <version> <ip>'
"""

from __future__ import annotations

import array
import hashlib
import hmac
import math
import struct
import sys
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

DEFAULT_PORT = 5001
DISCOVERY_QUERY = b"PMD0"
DISCOVERY_PROBE = b"PM_DISCOVER"
DISCOVERY_REPLY_PREFIX = b"PMA"
CMD_PAUSE = b"PMP1"
CMD_RESUME = b"PMR1"
CMD_PAUSE_AUTH = b"PMP2"
CMD_RESUME_AUTH = b"PMR2"
MAGIC_AUTH = b"PM05"
STREAM_AUTH_MAC_BYTES = 16
STREAM_KEY_BYTES = 16

SUPPORTED_SAMPLE_RATES = (8000, 16000, 24000, 32000, 44100, 48000)

QUALITY_PROFILES = {
    "studio": 48000,
    "48k": 48000,
    "balanced": 24000,
    "24k": 24000,
    "economy": 16000,
    "16k": 16000,
}

FMT_PCM_16 = 0
FMT_PCM_8 = 1
FMT_PCM_24 = 2
FMT_PCM_FLOAT32 = 3

FORMAT_SPECS = {
    "pcm16": (FMT_PCM_16, 2, "PCM 16-bit"),
    "pcm8": (FMT_PCM_8, 1, "PCM 8-bit"),
    "pcm24": (FMT_PCM_24, 3, "PCM 24-bit"),
    "float32": (FMT_PCM_FLOAT32, 4, "PCM Float 32-bit"),
}

FORMAT_ALIASES = {
    "16": "pcm16",
    "s16": "pcm16",
    "s16le": "pcm16",
    "pcm_16": "pcm16",
    "pcm16": "pcm16",
    "8": "pcm8",
    "u8": "pcm8",
    "pcm_8": "pcm8",
    "pcm8": "pcm8",
    "24": "pcm24",
    "s24": "pcm24",
    "s24le": "pcm24",
    "pcm_24": "pcm24",
    "pcm24": "pcm24",
    "f32": "float32",
    "float": "float32",
    "pcm_float": "float32",
    "float32": "float32",
}

LEGACY_TAG_BY_RATE = {
    48000: b"PM01",
    24000: b"PM02",
    16000: b"PM03",
}

_LEGACY_STRUCT = struct.Struct(">4sI")
_PM04_STRUCT = struct.Struct(">4sIIBBH")
_PM05_STRUCT = struct.Struct(">4sIIBBHI")
_CTRL_AUTH_STRUCT = struct.Struct(">4sQ")
_F32_STRUCT = struct.Struct("<f")

LEGACY_HEADER_SIZE = _LEGACY_STRUCT.size  # 8 bytes
PM04_HEADER_SIZE = _PM04_STRUCT.size      # 16 bytes
PM05_HEADER_SIZE = _PM05_STRUCT.size      # 20 bytes
CTRL_AUTH_SIZE = _CTRL_AUTH_STRUCT.size + STREAM_AUTH_MAC_BYTES  # 28 bytes
_IS_BIG_ENDIAN = sys.byteorder == "big"


def normalize_stream_key_hex(raw) -> str:
    text = str(raw or "").strip().lower()
    if len(text) != STREAM_KEY_BYTES * 2:
        return ""
    try:
        bytes.fromhex(text)
    except ValueError:
        return ""
    if any(c not in "0123456789abcdef" for c in text):
        return ""
    return text


def decode_stream_key(raw) -> bytes:
    if isinstance(raw, (bytes, bytearray, memoryview)):
        b = bytes(raw)
        return b if len(b) == STREAM_KEY_BYTES else b""
    norm = normalize_stream_key_hex(raw)
    return bytes.fromhex(norm) if norm else b""


def normalize_format_name(name: str | None) -> str:
    if not name:
        return "pcm16"
    key = name.strip().lower().replace("-", "_")
    if key not in FORMAT_ALIASES:
        raise ValueError(f"Unsupported audio format '{name}'. Choose from: pcm16, pcm8, pcm24, float32")
    return FORMAT_ALIASES[key]


def resolve_sample_rate(rate: int | None = None, quality: str | None = None) -> int:
    if quality:
        q = quality.strip().lower()
        if q not in QUALITY_PROFILES:
            raise ValueError(f"Unsupported quality profile '{quality}'. Choose from: studio, balanced, economy")
        return QUALITY_PROFILES[q]
    sr = int(rate or 48000)
    if sr not in SUPPORTED_SAMPLE_RATES:
        raise ValueError(
            f"Unsupported sample rate {sr} Hz. Choose from: {', '.join(str(r) for r in SUPPORTED_SAMPLE_RATES)}"
        )
    return sr


def format_code(fmt_name: str) -> int:
    return FORMAT_SPECS[normalize_format_name(fmt_name)][0]


def format_bytes_per_sample(fmt_name: str) -> int:
    return FORMAT_SPECS[normalize_format_name(fmt_name)][1]


def format_label(fmt_name: str) -> str:
    return FORMAT_SPECS[normalize_format_name(fmt_name)][2]


def is_legacy_standard(sample_rate: int, channels: int, fmt_name: str) -> bool:
    return (
        int(channels) == 1
        and normalize_format_name(fmt_name) == "pcm16"
        and int(sample_rate) in LEGACY_TAG_BY_RATE
    )


def frame_samples(sample_rate: int) -> int:
    return max(1, (int(sample_rate) * 10) // 1000)


def frame_payload_bytes(sample_rate: int, channels: int, fmt_name: str) -> int:
    ch = 2 if int(channels) == 2 else 1
    return frame_samples(sample_rate) * ch * format_bytes_per_sample(fmt_name)


def estimated_kbps(sample_rate: int, channels: int, fmt_name: str) -> int:
    ch = 2 if int(channels) == 2 else 1
    return (int(sample_rate) * ch * format_bytes_per_sample(fmt_name) * 8) // 1000


def wire_mode_label(transport: str, sample_rate: int, channels: int, fmt_name: str, stream_key: str = "") -> str:
    if decode_stream_key(stream_key):
        return "PM05"
    tr = (transport or "udp").upper()
    if is_legacy_standard(sample_rate, channels, fmt_name):
        if tr == "TCP":
            return "RAW"
        return LEGACY_TAG_BY_RATE[int(sample_rate)].decode("ascii")
    return "PM04"


def build_silence_payload(sample_rate: int, channels: int, fmt_name: str) -> bytes:
    n = frame_payload_bytes(sample_rate, channels, fmt_name)
    fill = b"\x80" if normalize_format_name(fmt_name) == "pcm8" else b"\x00"
    return fill * n


def build_packet_pm05(
    epoch: int,
    seq: int,
    sample_rate: int,
    channels: int,
    fmt_name: str,
    payload: bytes,
    key_bytes: bytes,
) -> bytes:
    key = decode_stream_key(key_bytes)
    if len(key) != STREAM_KEY_BYTES:
        raise ValueError("PM05 requires a 16-byte stream key")
    ep = int(epoch) & 0xFFFFFFFF
    if ep == 0:
        raise ValueError("PM05 epoch must be non-zero")
    fmt_name = normalize_format_name(fmt_name)
    ch = 2 if int(channels) == 2 else 1
    seq32 = int(seq) & 0xFFFFFFFF
    hdr = _PM05_STRUCT.pack(MAGIC_AUTH, ep, seq32, ch, format_code(fmt_name), 0, int(sample_rate))
    body = hdr + bytes(payload)
    tag = hmac.new(key, body, hashlib.sha256).digest()[:STREAM_AUTH_MAC_BYTES]
    return body + tag


def pack_auth_ctrl_cmd(cmd: bytes, ctrl_seq: int, key_bytes: bytes) -> bytes:
    key = decode_stream_key(key_bytes)
    if len(key) != STREAM_KEY_BYTES:
        raise ValueError("Authenticated control command requires a 16-byte key")
    magic = CMD_PAUSE_AUTH if cmd in (CMD_PAUSE, CMD_PAUSE_AUTH) else CMD_RESUME_AUTH
    body = _CTRL_AUTH_STRUCT.pack(magic, int(ctrl_seq))
    tag = hmac.new(key, body, hashlib.sha256).digest()[:STREAM_AUTH_MAC_BYTES]
    return body + tag


def verify_auth_ctrl_cmd(data: bytes, key_bytes: bytes, last_seq: int = 0):
    key = decode_stream_key(key_bytes)
    if len(key) != STREAM_KEY_BYTES or len(data) != CTRL_AUTH_SIZE:
        return None
    magic, seq = _CTRL_AUTH_STRUCT.unpack_from(data, 0)
    if magic not in (CMD_PAUSE_AUTH, CMD_RESUME_AUTH):
        return None
    if seq <= int(last_seq):
        return None
    expected = hmac.new(key, data[:12], hashlib.sha256).digest()[:STREAM_AUTH_MAC_BYTES]
    if not hmac.compare_digest(expected, data[12:]):
        return None
    return magic, seq


def build_udp_packet(
    seq: int,
    sample_rate: int,
    channels: int,
    fmt_name: str,
    payload: bytes,
    stream_key: bytes | str = b"",
    epoch: int = 0,
) -> bytes:
    key = decode_stream_key(stream_key)
    if key:
        return build_packet_pm05(epoch or 1, seq, sample_rate, channels, fmt_name, payload, key)
    fmt_name = normalize_format_name(fmt_name)
    ch = 2 if int(channels) == 2 else 1
    seq32 = int(seq) & 0xFFFFFFFF
    if is_legacy_standard(sample_rate, ch, fmt_name):
        magic = LEGACY_TAG_BY_RATE[int(sample_rate)]
        return _LEGACY_STRUCT.pack(magic, seq32) + payload
    return _PM04_STRUCT.pack(b"PM04", seq32, int(sample_rate), ch, format_code(fmt_name), 0) + payload


def build_tcp_chunk(
    seq: int,
    sample_rate: int,
    channels: int,
    fmt_name: str,
    payload: bytes,
    stream_key: bytes | str = b"",
    epoch: int = 0,
) -> bytes:
    key = decode_stream_key(stream_key)
    if key:
        return build_packet_pm05(epoch or 1, seq, sample_rate, channels, fmt_name, payload, key)
    fmt_name = normalize_format_name(fmt_name)
    ch = 2 if int(channels) == 2 else 1
    if is_legacy_standard(sample_rate, ch, fmt_name):
        return payload
    seq32 = int(seq) & 0xFFFFFFFF
    return _PM04_STRUCT.pack(b"PM04", seq32, int(sample_rate), ch, format_code(fmt_name), 0) + payload


@dataclass(frozen=True)
class ParsedTarget:
    host: str
    port: int | None = None
    transport: str | None = None
    stream_key: str = ""


def parse_target_uri(raw: str) -> ParsedTarget:
    """Parse 'phonemic://192.168.1.50:5001?t=UDP[&k=<32hex>]', 'host:port', or 'host'."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("Empty target host/URI")
    if text.lower().startswith("phonemic://"):
        parsed = urlparse(text)
        host = (parsed.hostname or "").strip()
        if not host:
            raise ValueError(f"Missing host in pairing URI: {raw}")
        port = parsed.port
        if port is not None and not (1 <= port <= 65535):
            raise ValueError(f"Invalid port in pairing URI: {port}")
        qs = parse_qs(parsed.query)
        tr_vals = qs.get("t") or qs.get("transport") or []
        tr = tr_vals[0].strip().lower() if tr_vals else None
        if tr not in (None, "udp", "tcp"):
            tr = None
        key_vals = qs.get("k") or qs.get("key") or []
        key_hex = normalize_stream_key_hex(key_vals[0]) if key_vals else ""
        return ParsedTarget(host=host, port=port, transport=tr, stream_key=key_hex)

    if ":" in text and text.count(":") == 1:
        host_part, port_part = text.split(":", 1)
        host_part = host_part.strip()
        if not host_part:
            raise ValueError(f"Invalid target '{raw}'")
        try:
            port = int(port_part.strip())
        except ValueError as exc:
            raise ValueError(f"Invalid port in '{raw}'") from exc
        if not (1 <= port <= 65535):
            raise ValueError(f"Port out of range (1..65535): {port}")
        return ParsedTarget(host=host_part, port=port)

    return ParsedTarget(host=text)


def db_to_gain(gain_db: float) -> float:
    clamped = max(-12.0, min(12.0, float(gain_db)))
    return math.pow(10.0, clamped / 20.0)


def convert_pcm16_to_target(
    pcm16_bytes: bytes,
    src_rate: int,
    src_channels: int,
    dst_rate: int,
    dst_channels: int,
    dst_format: str,
) -> bytes:
    """Convert raw little-endian s16 PCM into target rate, channels, and wire format."""
    dst_format = normalize_format_name(dst_format)
    src_ch = 2 if int(src_channels) == 2 else 1
    dst_ch = 2 if int(dst_channels) == 2 else 1
    src_rate = int(src_rate)
    dst_rate = int(dst_rate)

    if src_rate == dst_rate and src_ch == dst_ch and dst_format == "pcm16":
        return pcm16_bytes

    samples = array.array("h")
    samples.frombytes(pcm16_bytes)
    if _IS_BIG_ENDIAN:
        samples.byteswap()

    src_frames = len(samples) // src_ch
    if src_frames <= 0:
        return build_silence_payload(dst_rate, dst_ch, dst_format)

    # Channel remix first at source rate
    if src_ch == 2 and dst_ch == 1:
        remixed = array.array("h", ((samples[i * 2] + samples[i * 2 + 1]) // 2 for i in range(src_frames)))
    elif src_ch == 1 and dst_ch == 2:
        remixed = array.array("h")
        for s in samples[:src_frames]:
            remixed.append(s)
            remixed.append(s)
    else:
        remixed = samples[: src_frames * src_ch]

    # Resample linearly if rates differ
    target_frames = frame_samples(dst_rate)
    if src_rate != dst_rate:
        out_samples = array.array("h")
        denom = max(1, target_frames - 1)
        src_max = max(0, src_frames - 1)
        for i in range(target_frames):
            pos = (i * src_max) / denom
            idx0 = int(pos)
            idx1 = min(src_max, idx0 + 1)
            frac = pos - idx0
            base0 = idx0 * dst_ch
            base1 = idx1 * dst_ch
            for c in range(dst_ch):
                s0 = remixed[base0 + c]
                s1 = remixed[base1 + c]
                val = int(round(s0 + (s1 - s0) * frac))
                if val > 32767:
                    val = 32767
                elif val < -32768:
                    val = -32768
                out_samples.append(val)
    else:
        out_samples = remixed

    if dst_format == "pcm16":
        if _IS_BIG_ENDIAN:
            out_samples.byteswap()
        return out_samples.tobytes()

    if dst_format == "pcm8":
        out = bytearray(len(out_samples))
        for i, s in enumerate(out_samples):
            v = (s >> 8) + 128
            out[i] = 255 if v > 255 else (0 if v < 0 else v)
        return bytes(out)

    if dst_format == "pcm24":
        out = bytearray(len(out_samples) * 3)
        off = 0
        for s in out_samples:
            v = s << 8
            out[off] = v & 0xFF
            out[off + 1] = (v >> 8) & 0xFF
            out[off + 2] = (v >> 16) & 0xFF
            off += 3
        return bytes(out)

    # float32
    out = bytearray(len(out_samples) * 4)
    off = 0
    inv = 1.0 / 32768.0
    for s in out_samples:
        _F32_STRUCT.pack_into(out, off, s * inv)
        off += 4
    return bytes(out)


class FrameProcessor:
    """Applies software gain, computes peak dBFS & RMS level, and 16-band spectrum energy."""

    def __init__(self):
        self._cos = [[math.cos(2.0 * math.pi * (k + 1) * n / 32.0) for n in range(32)] for k in range(16)]
        self._sin = [[math.sin(2.0 * math.pi * (k + 1) * n / 32.0) for n in range(32)] for k in range(16)]
        self._spectrum = [0.0] * 16
        self._wave = [0.0] * 32
        self.last_level = 0.0
        self.last_db = -60.0
        self.last_rms = 0.0

    def reset(self):
        self._spectrum = [0.0] * 16
        self._wave = [0.0] * 32
        self.last_level = 0.0
        self.last_db = -60.0
        self.last_rms = 0.0

    def process(
        self,
        payload: bytes,
        fmt_name: str,
        channels: int,
        gain_mult: float = 1.0,
        build_visualizer: bool = True,
    ) -> tuple[bytes, float, float, list[float], list[float]]:
        fmt_name = normalize_format_name(fmt_name)
        ch = 2 if int(channels) == 2 else 1
        bps = format_bytes_per_sample(fmt_name)
        stride = bps * ch
        total_frames = len(payload) // stride
        if total_frames <= 0:
            self.last_level = 0.0
            self.last_db = -60.0
            self.last_rms = 0.0
            return payload, 0.0, -60.0, list(self._wave), list(self._spectrum)

        apply_gain = abs(gain_mult - 1.0) > 0.02
        max_abs = 0.0
        sq_sum = 0.0
        sample_count = total_frames * ch

        wave_sums = [0.0] * 32
        wave_counts = [0] * 32

        if fmt_name == "pcm16":
            arr = array.array("h")
            arr.frombytes(payload[: total_frames * stride])
            if _IS_BIG_ENDIAN:
                arr.byteswap()
            inv = 1.0 / 32768.0
            for f_idx in range(total_frames):
                mono = 0.0
                base = f_idx * ch
                for c in range(ch):
                    s = arr[base + c]
                    if apply_gain:
                        s = int(round(s * gain_mult))
                        if s > 32767:
                            s = 32767
                        elif s < -32768:
                            s = -32768
                        arr[base + c] = s
                    norm = s * inv
                    an = -norm if norm < 0.0 else norm
                    if an > max_abs:
                        max_abs = an
                    sq_sum += norm * norm
                    mono += norm
                if build_visualizer:
                    b = (f_idx * 32) // total_frames
                    wave_sums[b] += mono / ch
                    wave_counts[b] += 1
            if apply_gain:
                if _IS_BIG_ENDIAN:
                    arr.byteswap()
                out_bytes = arr.tobytes()
            else:
                out_bytes = payload

        elif fmt_name == "pcm8":
            buf = bytearray(payload[: total_frames * stride])
            inv = 1.0 / 128.0
            for f_idx in range(total_frames):
                mono = 0.0
                base = f_idx * ch
                for c in range(ch):
                    centered = buf[base + c] - 128
                    if apply_gain:
                        centered = int(round(centered * gain_mult))
                        if centered > 127:
                            centered = 127
                        elif centered < -128:
                            centered = -128
                        buf[base + c] = centered + 128
                    norm = centered * inv
                    an = -norm if norm < 0.0 else norm
                    if an > max_abs:
                        max_abs = an
                    sq_sum += norm * norm
                    mono += norm
                if build_visualizer:
                    b = (f_idx * 32) // total_frames
                    wave_sums[b] += mono / ch
                    wave_counts[b] += 1
            out_bytes = bytes(buf) if apply_gain else payload

        elif fmt_name == "pcm24":
            buf = bytearray(payload[: total_frames * stride])
            inv = 1.0 / 8388608.0
            off = 0
            for f_idx in range(total_frames):
                mono = 0.0
                for _ in range(ch):
                    b0 = buf[off]
                    b1 = buf[off + 1]
                    b2 = buf[off + 2]
                    val = (b2 << 16) | (b1 << 8) | b0
                    if val & 0x800000:
                        val -= 0x1000000
                    if apply_gain:
                        val = int(round(val * gain_mult))
                        if val > 8388607:
                            val = 8388607
                        elif val < -8388608:
                            val = -8388608
                        buf[off] = val & 0xFF
                        buf[off + 1] = (val >> 8) & 0xFF
                        buf[off + 2] = (val >> 16) & 0xFF
                    norm = val * inv
                    an = -norm if norm < 0.0 else norm
                    if an > max_abs:
                        max_abs = an
                    sq_sum += norm * norm
                    mono += norm
                    off += 3
                if build_visualizer:
                    b = (f_idx * 32) // total_frames
                    wave_sums[b] += mono / ch
                    wave_counts[b] += 1
            out_bytes = bytes(buf) if apply_gain else payload

        else:  # float32
            buf = bytearray(payload[: total_frames * stride])
            off = 0
            for f_idx in range(total_frames):
                mono = 0.0
                for _ in range(ch):
                    f = _F32_STRUCT.unpack_from(buf, off)[0]
                    if not math.isfinite(f):
                        f = 0.0
                    if apply_gain:
                        f = max(-1.0, min(1.0, f * gain_mult))
                        _F32_STRUCT.pack_into(buf, off, f)
                    else:
                        f = max(-1.0, min(1.0, f))
                    an = -f if f < 0.0 else f
                    if an > max_abs:
                        max_abs = an
                    sq_sum += f * f
                    mono += f
                    off += 4
                if build_visualizer:
                    b = (f_idx * 32) // total_frames
                    wave_sums[b] += mono / ch
                    wave_counts[b] += 1
            out_bytes = bytes(buf) if apply_gain else payload

        level = max(0.0, min(1.0, max_abs))
        db = max(-60.0, min(0.0, 20.0 * math.log10(level))) if level > 1e-4 else -60.0
        self.last_level = level
        self.last_db = db
        self.last_rms = math.sqrt(sq_sum / max(1, sample_count))

        if build_visualizer:
            for i in range(32):
                c = wave_counts[i]
                v = wave_sums[i] / c if c > 0 else 0.0
                self._wave[i] = max(-1.0, min(1.0, v))
            for k in range(16):
                re = 0.0
                im = 0.0
                ck = self._cos[k]
                sk = self._sin[k]
                for n in range(32):
                    x = self._wave[n]
                    re += x * ck[n]
                    im -= x * sk[n]
                mag = min(1.0, math.sqrt(re * re + im * im) / 8.0)
                self._spectrum[k] = max(mag, self._spectrum[k] * 0.65)

        return out_bytes, level, db, list(self._wave), list(self._spectrum)
