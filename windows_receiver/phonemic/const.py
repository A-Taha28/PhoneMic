"""Protocol, audio and application constants (wire protocol is unchanged from v0.8)."""

VERSION = "1.4.4"
APP_NAME = "PhoneMic Receiver"

# --- Network / wire protocol (must match PhoneMicService.kt) -----------------
DEFAULT_PORT = 5001
DEFAULT_VC_PORT = 5002            # Voice Chat room control + 16 kHz PCM audio relay
VC_SAMPLE_RATE = 16000
VC_CHANNELS = 1
VC_FRAME_SAMPLES = 160            # 10 ms at 16 kHz mono
VC_FRAME_BYTES = VC_FRAME_SAMPLES * 2
VC_MAGIC_DISCOVER = b"PMVD"
VC_MAGIC_ROOM_INFO = b"PMVR"
VC_MAGIC_JOIN = b"PMVJ"
VC_MAGIC_JOIN_ACK = b"PMVK"
VC_MAGIC_PEER_SYNC = b"PMVP"
VC_MAGIC_LEAVE = b"PMVL"
VC_MAGIC_AUDIO = b"PMVA"
PACKET_MAGIC = b"PM01"            # 'PM01' + uint32 big-endian seq + 16-bit LE mono PCM (48 kHz)
PACKET_MAGIC_48K = b"PM01"
PACKET_MAGIC_24K = b"PM02"        # 24 kHz Balanced (240 samples = 480 bytes)
PACKET_MAGIC_16K = b"PM03"        # 16 kHz Low-Bandwidth (160 samples = 320 bytes)
PACKET_MAGIC_EXT = b"PM04"        # Extended self-describing 16-byte header (rate, channels, format)
PACKET_MAGIC_AUTH = b"PM05"       # Authenticated 20-byte header + PCM + 16-byte HMAC-SHA256 tag
FMT_PCM_16 = 0
FMT_PCM_8 = 1
FMT_PCM_24 = 2
FMT_PCM_FLOAT32 = 3
FMT_BYTES_PER_SAMPLE = {
    FMT_PCM_16: 2,
    FMT_PCM_8: 1,
    FMT_PCM_24: 3,
    FMT_PCM_FLOAT32: 4,
}
DISCOVERY_PROBE = b"PM_DISCOVER"
DISCOVERY_REPLY = b"PMA1"         # reply / beacon: b"PMA1 <version> <ip>"
CMD_PAUSE = b"PMP1"
CMD_RESUME = b"PMR1"
CMD_PAUSE_AUTH = b"PMP2"
CMD_RESUME_AUTH = b"PMR2"
STREAM_AUTH_MAC_BYTES = 16
SIO_UDP_CONNRESET = 0x9800000C    # stop Windows turning ICMP port-unreachable into recv errors

# --- Audio ---------------------------------------------------------------------
SAMPLE_RATE = 48000
FRAME = 480                       # samples per packet (10 ms)
PCM_BYTES = FRAME * 2
FRAME_MS = 1000.0 * FRAME / SAMPLE_RATE

CABLE_HINT = "CABLE Input"
VB_CABLE_URL = "https://vb-audio.com/Cable/"

# --- Misc ------------------------------------------------------------------------
STREAM_TIMEOUT_S = 1.5            # no packets for this long == stream considered gone
MUTEX_NAME = "Local\\PhoneMicReceiverSingleInstance"
INSTANCE_PORT = 47511             # loopback only: a second launch asks the running copy to show its window
