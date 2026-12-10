"""Zero-numpy wire-protocol framing and stream parsing helpers.

Preserves full backwards compatibility with all shipped PhoneMic Android APKs:
  * UDP: 'PM01' (48 kHz), 'PM02' (24 kHz), 'PM03' (16 kHz) + big-endian uint32 seq + 16-bit LE mono PCM
         'PM04' extended 16B header: magic(4) + seq(u32) + rate(u32) + ch(u8) + fmt(u8) + flags(u16)
  * TCP: Unframed raw 16-bit LE mono PCM (960 B @ 48 kHz, 480 B @ 24 kHz, 320 B @ 16 kHz per 10 ms),
         plus strict byte-0 dual-header auto-detection for compatible framed PM01..PM04 TCP streams.
"""
import hashlib
import hmac
import struct
import threading
from collections import deque

from .const import (
    CMD_PAUSE,
    CMD_PAUSE_AUTH,
    CMD_RESUME,
    CMD_RESUME_AUTH,
    FMT_BYTES_PER_SAMPLE,
    FMT_PCM_16,
    PACKET_MAGIC_16K,
    PACKET_MAGIC_24K,
    PACKET_MAGIC_48K,
    PACKET_MAGIC_AUTH,
    PACKET_MAGIC_EXT,
    STREAM_AUTH_MAC_BYTES,
)

RAW_TCP_RATES = (48000, 24000, 16000)
RATE_TO_FRAME_BYTES = {48000: 960, 24000: 480, 16000: 320}
MAGIC_TO_RATE = {
    PACKET_MAGIC_48K: 48000,
    PACKET_MAGIC_24K: 24000,
    PACKET_MAGIC_16K: 16000,
}

MAGIC_48K_U32 = 0x504D3031  # b"PM01"
MAGIC_24K_U32 = 0x504D3032  # b"PM02"
MAGIC_16K_U32 = 0x504D3033  # b"PM03"
MAGIC_EXT_U32 = 0x504D3034  # b"PM04"
MAGIC_AUTH_U32 = 0x504D3035  # b"PM05"
MAGIC_U32_TO_RATE = {
    MAGIC_48K_U32: 48000,
    MAGIC_24K_U32: 24000,
    MAGIC_16K_U32: 16000,
}

_PM04_STRUCT = struct.Struct(">IIIBBH")
PM04_HEADER_BYTES = _PM04_STRUCT.size  # 16 bytes
_PM05_STRUCT = struct.Struct(">IIIBBHI")
PM05_HEADER_BYTES = _PM05_STRUCT.size  # 20 bytes
_CTRL_AUTH_STRUCT = struct.Struct(">4sQ")
CTRL_AUTH_BYTES = _CTRL_AUTH_STRUCT.size + STREAM_AUTH_MAC_BYTES  # 28 bytes
STREAM_KEY_BYTES = 16
MIN_EXT_RATE = 8000
MAX_EXT_RATE = 192000

MAX_TCP_ACCUM_BYTES = 65536     # ~680 ms at 48 kHz mono; protects memory against malformed streams
TCP_HEADER_PEEK_CAP = 8192      # accommodates 2 consecutive 48 kHz stereo float32 PM04 frames (7712 B)
_MAX_FRAMED_START_SEQ = 16
_MASK32 = 0xFFFFFFFF
_REPLAY_MAX_AHEAD = 60000


def normalize_stream_key_hex(raw) -> str:
    """Return canonical lowercase 32-char hex key, or '' if invalid."""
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
    """Decode a 16-byte stream auth key from hex string or bytes; returns b'' if invalid."""
    if isinstance(raw, (bytes, bytearray, memoryview)):
        b = bytes(raw)
        return b if len(b) == STREAM_KEY_BYTES else b""
    norm = normalize_stream_key_hex(raw)
    return bytes.fromhex(norm) if norm else b""


def build_pairing_uri(ip: str, port: int, transport: str = "UDP", stream_key: str = "", require_auth: bool = False) -> str:
    """Build phonemic:// QR pairing URI, appending &k=<hex> when auth is enabled with a valid key."""
    tr = "TCP" if str(transport or "").upper() == "TCP" else "UDP"
    base = f"phonemic://{ip}:{int(port)}?t={tr}"
    if require_auth:
        norm = normalize_stream_key_hex(stream_key)
        if norm:
            return f"{base}&k={norm}"
    return base


def pm04_frame_bytes(sample_rate: int, channels: int, fmt_code: int) -> int:
    """Compute exact 10 ms PCM payload byte size for validated PM04 parameters, or 0 if invalid."""
    if not (MIN_EXT_RATE <= sample_rate <= MAX_EXT_RATE):
        return 0
    if channels not in (1, 2):
        return 0
    bps = FMT_BYTES_PER_SAMPLE.get(fmt_code)
    if bps is None:
        return 0
    samples = max(1, (sample_rate * 10) // 1000)
    fb = samples * channels * bps
    if fb <= 0 or (PM04_HEADER_BYTES + fb) > (MAX_TCP_ACCUM_BYTES // 2):
        return 0
    return fb


def pm05_frame_bytes(sample_rate: int, channels: int, fmt_code: int) -> int:
    """Compute exact 10 ms PCM payload byte size for validated PM05 parameters, or 0 if invalid."""
    if not (MIN_EXT_RATE <= sample_rate <= MAX_EXT_RATE):
        return 0
    if channels not in (1, 2):
        return 0
    bps = FMT_BYTES_PER_SAMPLE.get(fmt_code)
    if bps is None:
        return 0
    samples = max(1, (sample_rate * 10) // 1000)
    fb = samples * channels * bps
    if fb <= 0 or (PM05_HEADER_BYTES + fb + STREAM_AUTH_MAC_BYTES) > (MAX_TCP_ACCUM_BYTES // 2):
        return 0
    return fb


def parse_pm04_header(buf, offset: int = 0):
    """Unpack and validate a 16-byte PM04 header at offset.

    Returns (seq, sample_rate, channels, fmt_code, frame_bytes) or None if invalid.
    """
    if len(buf) - offset < PM04_HEADER_BYTES:
        return None
    magic_u32, seq, sr, ch, fmt_code, _flags = _PM04_STRUCT.unpack_from(buf, offset)
    if magic_u32 != MAGIC_EXT_U32:
        return None
    fb = pm04_frame_bytes(sr, ch, fmt_code)
    if fb <= 0:
        return None
    return seq, sr, ch, fmt_code, fb


def parse_pm05_header(buf, offset: int = 0):
    """Unpack and validate a 20-byte PM05 header at offset.

    Returns (epoch, seq, sample_rate, channels, fmt_code, frame_bytes) or None if invalid.
    """
    if len(buf) - offset < PM05_HEADER_BYTES:
        return None
    magic_u32, epoch, seq, ch, fmt_code, _flags, sr = _PM05_STRUCT.unpack_from(buf, offset)
    if magic_u32 != MAGIC_AUTH_U32 or epoch == 0:
        return None
    fb = pm05_frame_bytes(sr, ch, fmt_code)
    if fb <= 0:
        return None
    return epoch, seq, sr, ch, fmt_code, fb


def pack_pm05_packet(
    epoch: int,
    seq: int,
    sample_rate: int,
    channels: int,
    fmt_code: int,
    pcm: bytes,
    key_bytes: bytes,
    flags: int = 0,
) -> bytes:
    """Build a signed PM05 frame: 20-byte header + PCM payload + 16-byte HMAC-SHA256 tag."""
    if len(key_bytes) != STREAM_KEY_BYTES:
        raise ValueError("PM05 requires a 16-byte key")
    ep = int(epoch) & _MASK32
    if ep == 0:
        raise ValueError("PM05 epoch must be non-zero")
    ch = 2 if int(channels) == 2 else 1
    hdr = _PM05_STRUCT.pack(
        MAGIC_AUTH_U32,
        ep,
        int(seq) & _MASK32,
        ch,
        int(fmt_code) & 0xFF,
        int(flags) & 0xFFFF,
        int(sample_rate),
    )
    body = hdr + bytes(pcm)
    tag = hmac.new(key_bytes, body, hashlib.sha256).digest()[:STREAM_AUTH_MAC_BYTES]
    return body + tag


def verify_pm05_packet(pkt, key_bytes: bytes):
    """Verify a UDP PM05 datagram with key_bytes.

    Returns (epoch, seq, sample_rate, channels, fmt_code, pcm_bytes) or None if invalid/forged.
    """
    if len(key_bytes) != STREAM_KEY_BYTES:
        return None
    mv = memoryview(pkt)
    try:
        n = len(mv)
        if n < PM05_HEADER_BYTES + STREAM_AUTH_MAC_BYTES:
            return None
        parsed = parse_pm05_header(mv, 0)
        if parsed is None:
            return None
        epoch, seq, sr, ch, fmt_code, _fb = parsed
        stride = ch * FMT_BYTES_PER_SAMPLE[fmt_code]
        payload_len = n - PM05_HEADER_BYTES - STREAM_AUTH_MAC_BYTES
        if payload_len < stride or (payload_len % stride) != 0:
            return None
        if (PM05_HEADER_BYTES + payload_len + STREAM_AUTH_MAC_BYTES) > (MAX_TCP_ACCUM_BYTES // 2):
            return None
        body_end = PM05_HEADER_BYTES + payload_len
        expected = hmac.new(key_bytes, mv[:body_end], hashlib.sha256).digest()[:STREAM_AUTH_MAC_BYTES]
        if not hmac.compare_digest(expected, bytes(mv[body_end:n])):
            return None
        return epoch, seq, sr, ch, fmt_code, bytes(mv[PM05_HEADER_BYTES:body_end])
    finally:
        mv.release()


def pack_auth_cmd(cmd: bytes, ctrl_seq: int, key_bytes: bytes) -> bytes:
    """Build a 28-byte signed control command ('PMP2' / 'PMR2' + u64 seq + 16B HMAC-SHA256)."""
    if len(key_bytes) != STREAM_KEY_BYTES:
        raise ValueError("Authenticated control command requires a 16-byte key")
    if cmd in (CMD_PAUSE, CMD_PAUSE_AUTH):
        magic = CMD_PAUSE_AUTH
    elif cmd in (CMD_RESUME, CMD_RESUME_AUTH):
        magic = CMD_RESUME_AUTH
    else:
        raise ValueError(f"Unsupported control command: {cmd!r}")
    body = _CTRL_AUTH_STRUCT.pack(magic, int(ctrl_seq))
    tag = hmac.new(key_bytes, body, hashlib.sha256).digest()[:STREAM_AUTH_MAC_BYTES]
    return body + tag


def verify_auth_cmd(data: bytes, key_bytes: bytes, last_seq: int = 0):
    """Verify a 28-byte PMP2/PMR2 control packet. Returns (magic_4B, ctrl_seq) or None."""
    if len(key_bytes) != STREAM_KEY_BYTES or len(data) != CTRL_AUTH_BYTES:
        return None
    magic, seq = _CTRL_AUTH_STRUCT.unpack_from(data, 0)
    if magic not in (CMD_PAUSE_AUTH, CMD_RESUME_AUTH):
        return None
    if seq <= int(last_seq):
        return None
    expected = hmac.new(key_bytes, data[:12], hashlib.sha256).digest()[:STREAM_AUTH_MAC_BYTES]
    if not hmac.compare_digest(expected, data[12:]):
        return None
    return magic, seq


class StreamReplayGuard:
    """Bounded per-epoch 64-packet sliding anti-replay window across UDP and TCP."""

    def __init__(self, max_epochs: int = 64):
        self._max_epochs = max(4, int(max_epochs))
        self._lock = threading.Lock()
        self._epochs = {}          # epoch -> [max_seq, mask_64]
        self._order = deque()

    def reset(self):
        with self._lock:
            self._epochs.clear()
            self._order.clear()

    def accept(self, epoch: int, seq: int) -> bool:
        ep = int(epoch) & _MASK32
        sq = int(seq) & _MASK32
        if ep == 0:
            return False
        with self._lock:
            state = self._epochs.get(ep)
            if state is None:
                if len(self._epochs) >= self._max_epochs:
                    oldest = self._order.popleft()
                    self._epochs.pop(oldest, None)
                self._epochs[ep] = [sq, 1]
                self._order.append(ep)
                return True
            max_seq, mask = state
            diff = ((sq - max_seq + 0x80000000) & _MASK32) - 0x80000000
            if diff > 0:
                if diff > _REPLAY_MAX_AHEAD:
                    return False
                if diff >= 64:
                    mask = 1
                else:
                    mask = ((mask << diff) | 1) & 0xFFFFFFFFFFFFFFFF
                state[0] = sq
                state[1] = mask
                return True
            if diff >= -63:
                bit = 1 << (-diff)
                if (mask & bit) != 0:
                    return False
                state[1] = mask | bit
                return True
            return False


class TcpStreamParser:
    """Per-connection stateful TCP parser supporting unframed raw PCM (48k/24k/16k),
    optional byte-0 dual-header framed compat (PM01..PM04), and HMAC-authenticated PM05 streams.
    """

    def __init__(self, default_rate=48000, stream_key=b"", require_auth: bool = False):
        rate = int(default_rate) if default_rate in RATE_TO_FRAME_BYTES else 48000
        self.default_rate = rate
        self.sample_rate = rate
        self.frame_bytes = RATE_TO_FRAME_BYTES[rate]
        self.channels = 1
        self.fmt_code = FMT_PCM_16
        self.stream_key = decode_stream_key(stream_key)
        self.require_auth = bool(require_auth)
        self.authenticated = False
        self.last_epochs = []       # parallel to latest feed_ex() frames (epoch u32 or 0)
        self.mode = "unknown"       # "unknown" -> "raw" | "framed" | "framed_auth"
        self.acc = bytearray()
        self.pos = 0

    @property
    def buffered_bytes(self):
        return len(self.acc) - self.pos

    def feed(self, chunk):
        """Backwards-compatible 3-tuple API: returns [(seq | None, pcm_bytes, sample_rate), ...]."""
        return [(seq, pcm, sr) for seq, pcm, sr, _, _ in self.feed_ex(chunk)]

    def feed_ex(self, chunk):
        """Append bytes/memoryview and return list of (seq | None, pcm_bytes, sample_rate, channels, fmt_code)."""
        self.last_epochs = []
        if not chunk:
            return []
        if self.buffered_bytes + len(chunk) > MAX_TCP_ACCUM_BYTES:
            raise BufferError(f"TCP accumulator exceeded {MAX_TCP_ACCUM_BYTES} bytes")

        self.acc.extend(chunk)
        frames = []
        epochs = []

        if self.mode == "unknown":
            self._detect_mode()

        if self.mode == "raw":
            if self.require_auth:
                raise ValueError("Authentication required: unframed TCP stream rejected")
            fb = self.frame_bytes
            sr = self.sample_rate
            mv = memoryview(self.acc)
            try:
                while (len(self.acc) - self.pos) >= fb:
                    end = self.pos + fb
                    frames.append((None, bytes(mv[self.pos:end]), sr, 1, FMT_PCM_16))
                    epochs.append(0)
                    self.pos = end
            finally:
                mv.release()
        elif self.mode == "framed":
            if self.require_auth:
                raise ValueError("Authentication required: unauthenticated framed TCP stream rejected")
            mv = memoryview(self.acc)
            try:
                while (len(self.acc) - self.pos) >= 8:
                    magic_u32, seq = struct.unpack_from(">II", self.acc, self.pos)
                    if magic_u32 == MAGIC_EXT_U32:
                        if (len(self.acc) - self.pos) < PM04_HEADER_BYTES:
                            break
                        parsed = parse_pm04_header(self.acc, self.pos)
                        if parsed is None:
                            raise ValueError("Invalid PM04 parameters inside framed TCP stream")
                        seq, sr, ch, fmt_code, fb = parsed
                        hdr_len = PM04_HEADER_BYTES
                    else:
                        sr = MAGIC_U32_TO_RATE.get(magic_u32)
                        if sr is None:
                            raise ValueError("Invalid magic inside framed TCP stream")
                        ch = 1
                        fmt_code = FMT_PCM_16
                        fb = RATE_TO_FRAME_BYTES[sr]
                        hdr_len = 8

                    if (len(self.acc) - self.pos) < hdr_len + fb:
                        break
                    start = self.pos + hdr_len
                    end = start + fb
                    self.sample_rate = sr
                    self.channels = ch
                    self.fmt_code = fmt_code
                    self.frame_bytes = fb
                    frames.append((seq, bytes(mv[start:end]), sr, ch, fmt_code))
                    epochs.append(0)
                    self.pos = end
            finally:
                mv.release()
        elif self.mode == "framed_auth":
            if len(self.stream_key) != STREAM_KEY_BYTES:
                raise ValueError("Missing stream authentication key")
            mv = memoryview(self.acc)
            try:
                while (len(self.acc) - self.pos) >= PM05_HEADER_BYTES:
                    parsed = parse_pm05_header(self.acc, self.pos)
                    if parsed is None:
                        raise ValueError("Invalid PM05 header inside authenticated TCP stream")
                    epoch, seq, sr, ch, fmt_code, fb = parsed
                    need = PM05_HEADER_BYTES + fb + STREAM_AUTH_MAC_BYTES
                    if (len(self.acc) - self.pos) < need:
                        break
                    body_end = self.pos + PM05_HEADER_BYTES + fb
                    mac_end = body_end + STREAM_AUTH_MAC_BYTES
                    expected = hmac.new(self.stream_key, mv[self.pos:body_end], hashlib.sha256).digest()[:STREAM_AUTH_MAC_BYTES]
                    if not hmac.compare_digest(expected, bytes(mv[body_end:mac_end])):
                        raise ValueError("Invalid PM05 MAC inside TCP stream")
                    self.authenticated = True
                    self.sample_rate = sr
                    self.channels = ch
                    self.fmt_code = fmt_code
                    self.frame_bytes = fb
                    frames.append((seq, bytes(mv[self.pos + PM05_HEADER_BYTES:body_end]), sr, ch, fmt_code))
                    epochs.append(epoch)
                    self.pos = mac_end
            finally:
                mv.release()

        self.last_epochs = epochs

        if self.pos > 0:
            if self.pos >= len(self.acc):
                self.acc.clear()
            else:
                del self.acc[:self.pos]
            self.pos = 0

        if len(self.acc) > MAX_TCP_ACCUM_BYTES:
            raise BufferError(f"TCP accumulator exceeded {MAX_TCP_ACCUM_BYTES} bytes")
        return frames

    def _lock_raw(self):
        if self.require_auth:
            raise ValueError("Authentication required: legacy or raw TCP stream rejected")
        self.mode = "raw"
        self.sample_rate = self.default_rate
        self.frame_bytes = RATE_TO_FRAME_BYTES[self.default_rate]
        self.channels = 1
        self.fmt_code = FMT_PCM_16

    def _detect_mode(self):
        avail = len(self.acc) - self.pos
        if avail < 4:
            return
        mv = memoryview(self.acc)
        try:
            head0 = bytes(mv[self.pos:self.pos + 4])
            if head0 == PACKET_MAGIC_AUTH:
                if len(self.stream_key) != STREAM_KEY_BYTES:
                    raise ValueError("Received PM05 stream but no valid stream key is configured")
                if avail < PM05_HEADER_BYTES:
                    return
                parsed0 = parse_pm05_header(self.acc, self.pos)
                if parsed0 is None:
                    raise ValueError("Invalid PM05 header")
                _ep0, _seq0, sr0, ch0, fmt0, fb0 = parsed0
                need = PM05_HEADER_BYTES + fb0 + STREAM_AUTH_MAC_BYTES
                if avail < need:
                    return
                body_end = self.pos + PM05_HEADER_BYTES + fb0
                mac_end = body_end + STREAM_AUTH_MAC_BYTES
                expected = hmac.new(self.stream_key, mv[self.pos:body_end], hashlib.sha256).digest()[:STREAM_AUTH_MAC_BYTES]
                if not hmac.compare_digest(expected, bytes(mv[body_end:mac_end])):
                    raise ValueError("Invalid PM05 authentication MAC")
                self.mode = "framed_auth"
                self.authenticated = True
                self.sample_rate = sr0
                self.channels = ch0
                self.fmt_code = fmt0
                self.frame_bytes = fb0
                return

            if self.require_auth:
                raise ValueError("Authentication required: expected PM05 stream")

            if head0 == PACKET_MAGIC_EXT:
                if avail < PM04_HEADER_BYTES:
                    return
                parsed0 = parse_pm04_header(self.acc, self.pos)
                if parsed0 is None:
                    self._lock_raw()
                    return
                seq0, sr0, ch0, fmt0, fb0 = parsed0
                need = PM04_HEADER_BYTES + fb0 + PM04_HEADER_BYTES
                if avail < need:
                    if avail >= TCP_HEADER_PEEK_CAP:
                        self._lock_raw()
                    return
                parsed1 = parse_pm04_header(self.acc, self.pos + PM04_HEADER_BYTES + fb0)
                if (
                    parsed1 is not None
                    and seq0 <= _MAX_FRAMED_START_SEQ
                    and parsed1[0] == ((seq0 + 1) & _MASK32)
                ):
                    self.mode = "framed"
                    self.sample_rate = sr0
                    self.channels = ch0
                    self.fmt_code = fmt0
                    self.frame_bytes = fb0
                else:
                    self._lock_raw()
                return

            sr0 = MAGIC_TO_RATE.get(head0)
            if sr0 is None:
                self._lock_raw()
                return

            fb0 = RATE_TO_FRAME_BYTES[sr0]
            need = 8 + fb0 + 8
            if avail < need:
                if avail >= TCP_HEADER_PEEK_CAP:
                    self._lock_raw()
                return

            seq0 = struct.unpack_from(">I", self.acc, self.pos + 4)[0]
            head1_off = self.pos + 8 + fb0
            head1 = bytes(mv[head1_off:head1_off + 4])
            seq1 = struct.unpack_from(">I", self.acc, head1_off + 4)[0]
            if head1 == head0 and seq0 <= _MAX_FRAMED_START_SEQ and seq1 == ((seq0 + 1) & _MASK32):
                self.mode = "framed"
                self.sample_rate = sr0
                self.channels = 1
                self.fmt_code = FMT_PCM_16
                self.frame_bytes = fb0
            else:
                self._lock_raw()
        finally:
            mv.release()
