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

from phonemic.const import (
    VC_FRAME_BYTES,
    VC_FRAME_SAMPLES,
    VC_MAGIC_JOIN,
    VC_MAGIC_LEAVE,
    VC_MAGIC_PEER_SYNC,
)
from phonemic.voicechat import (
    AUDIO_FLAG_AUTH_MAC,
    DiscoveredRoom,
    PeerJitterBuffer,
    VC_KDF_ITERATIONS,
    VC_PROTO_VERSION,
    VoiceChatManager,
    _hmac_tag16,
    canonical_pmvl_host,
    canonical_pmvp_client,
    canonical_pmvp_host,
    current_platform_id,
    decode_vc_audio_to_16k_mono,
    derive_room_token,
    derive_vc_master_key,
    derive_vc_session_key,
    discover_rooms,
    encode_ctrl_packet,
    make_password_proof,
    make_password_proof_v2,
    mix_pcm16_weighted,
    normalize_platform_id,
    pack_vc_audio,
    resample_mono_float,
    sign_ctrl_payload,
    strip_vc_audio_mac,
    unpack_vc_audio,
    verify_vc_audio_mac,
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
    assert len(host_vc._room_token) == 8
    assert host_vc._room_token != derive_room_token(host_vc._room_id, "pc-lounge", "pw42")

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

    # A1: Malformed peer_id values ("x", [1], 1e999) in JOIN/PEER_SYNC/LEAVE must not crash _handle_host_ctrl or _rx_loop
    for bad_pid in ("x", [1], float("inf")):
        for bad_magic in (VC_MAGIC_JOIN, VC_MAGIC_PEER_SYNC, VC_MAGIC_LEAVE):
            bad_payload = {
                "room_name": "pc-lounge",
                "room_token": host_vc._room_token.hex(),
                "proof": make_password_proof("pc-lounge", "pw42", host_vc._host_nonce),
                "peer_id": bad_pid,
                "nickname": "BadPayload",
            }
            host_vc._handle_host_ctrl(bad_magic, bad_payload, ("127.0.0.1", 55432), time.monotonic())
    bad_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # 1e999 is valid JSON representing Infinity -> OverflowError in naive int()
        for raw_json in (
            '{"room_name":"pc-lounge","room_token":"' + host_vc._room_token.hex() + '","peer_id":"x"}',
            '{"room_name":"pc-lounge","room_token":"' + host_vc._room_token.hex() + '","peer_id":[1]}',
            '{"room_name":"pc-lounge","room_token":"' + host_vc._room_token.hex() + '","peer_id":1e999}',
        ):
            bad_sock.sendto(VC_MAGIC_LEAVE + raw_json.encode("utf-8"), ("127.0.0.1", vc_port))
        time.sleep(0.08)
        rx_thread = next((t for t in host_vc._threads if t.name == "PM-VC-Rx"), None)
        assert rx_thread is not None and rx_thread.is_alive(), "PM-VC-Rx died on malformed packet"
    finally:
        bad_sock.close()

    # Mute / deafen toggles
    assert cli_vc.toggle_mute() is True
    assert cli_vc.toggle_deafen() is True
    assert cli_vc.snapshot().muted is True and cli_vc.snapshot().deafened is True

    # A4 & A5: Peer IP pinning, port-change preservation, and cross-IP peer_id collision protection
    cli_pid_cur = cli_vc.snapshot().self_peer_id
    cli_addr_cur = ("127.0.0.1", cli_vc._sock.getsockname()[1])
    cli_tok_hex = host_vc._room_token.hex()
    # Spoofed PEER_SYNC from a different IP must NOT overwrite cli_vc's stored IP/addr
    host_vc._handle_host_ctrl(
        VC_MAGIC_PEER_SYNC,
        {"room_token": cli_tok_hex, "peer_id": cli_pid_cur, "nickname": "Spoofed"},
        ("10.20.30.40", 55555),
        time.monotonic(),
    )
    assert host_vc._peers[cli_pid_cur].ip == "127.0.0.1"
    assert host_vc._peers[cli_pid_cur].addr == cli_addr_cur
    assert host_vc._peers[cli_pid_cur].nickname != "Spoofed"

    # Same IP changing port (rejoin/NAT rebind) keeps ID and updates port (v2 peer must sign PEER_SYNC with monotonic cseq)
    cli_skey = cli_vc._session_key
    assert cli_vc._client_proto_version == VC_PROTO_VERSION and cli_skey
    new_cli_port = cli_addr_cur[1] + 1 if cli_addr_cur[1] < 65000 else cli_addr_cur[1] - 1
    # Unsigned PEER_SYNC for a v2 peer must be rejected
    host_vc._handle_host_ctrl(
        VC_MAGIC_PEER_SYNC,
        {"room_token": cli_tok_hex, "peer_id": cli_pid_cur},
        ("127.0.0.1", new_cli_port),
        time.monotonic(),
    )
    assert host_vc._peers[cli_pid_cur].addr == cli_addr_cur
    # Signed PEER_SYNC with advancing cseq updates port cleanly
    rebind_cseq = cli_vc._tx_ctrl_seq + 100
    rebind_auth = _hmac_tag16(cli_skey, canonical_pmvp_client(cli_tok_hex, cli_pid_cur, rebind_cseq, True, "GuestPC")).hex()
    host_vc._handle_host_ctrl(
        VC_MAGIC_PEER_SYNC,
        {"room_token": cli_tok_hex, "peer_id": cli_pid_cur, "cseq": rebind_cseq, "muted": True, "nickname": "GuestPC", "auth": rebind_auth},
        ("127.0.0.1", new_cli_port),
        time.monotonic(),
    )
    assert host_vc._peers[cli_pid_cur].addr == ("127.0.0.1", new_cli_port)
    # Normal rejoin (JOIN) from same IP keeps existing peer_id
    rejoin_nonce = host_vc._client_nonces.get("127.0.0.1", (host_vc._host_nonce, 0.0))[0]
    host_vc._handle_host_ctrl(
        VC_MAGIC_JOIN,
        {
            "v": VC_PROTO_VERSION,
            "room_name": "pc-lounge",
            "nonce": rejoin_nonce,
            "proof_v2": make_password_proof_v2(cli_vc._master_key, "pc-lounge", rejoin_nonce),
            "peer_id": cli_pid_cur,
            "nickname": "GuestPC",
            "platform": "linux",
        },
        ("127.0.0.1", new_cli_port),
        time.monotonic(),
    )
    assert cli_pid_cur in host_vc._peers and host_vc._peers[cli_pid_cur].addr == ("127.0.0.1", new_cli_port)
    assert host_vc._peers[cli_pid_cur].proto_version == VC_PROTO_VERSION
    cli_vc._tx_ctrl_seq = 0
    # B1: Nonce cache bounds size via expired/oldest eviction rather than wiping recent clients
    from phonemic.const import VC_MAGIC_DISCOVER
    t_base = time.monotonic()
    for idx in range(250):
        host_vc._handle_host_ctrl(VC_MAGIC_DISCOVER, {"room_name": "pc-lounge"}, (f"10.10.0.{idx + 1}", 50000), t_base + idx * 0.001)
    host_vc._handle_host_ctrl(VC_MAGIC_DISCOVER, {"room_name": "pc-lounge"}, ("10.20.0.99", 50000), t_base + 1.0)
    for idx in range(20):
        host_vc._handle_host_ctrl(VC_MAGIC_DISCOVER, {"room_name": "pc-lounge"}, (f"10.30.0.{idx + 1}", 50000), t_base + 2.0 + idx * 0.001)
    assert "10.20.0.99" in host_vc._client_nonces and len(host_vc._client_nonces) <= 256
    # Restore real cli_vc port via signed PEER_SYNC
    restore_auth = _hmac_tag16(cli_skey, canonical_pmvp_client(cli_tok_hex, cli_pid_cur, 1, True, "GuestPC")).hex()
    host_vc._handle_host_ctrl(
        VC_MAGIC_PEER_SYNC,
        {"room_token": cli_tok_hex, "peer_id": cli_pid_cur, "cseq": 1, "muted": True, "nickname": "GuestPC", "auth": restore_auth},
        cli_addr_cur,
        time.monotonic(),
    )

    # A5: Colliding peer_id from a DIFFERENT IP must NOT hijack existing peer, and assigns a new random ID
    hijack_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    hijack_sock.bind(("127.0.0.1", 0))
    try:
        from phonemic.voicechat import decode_ctrl_packet, VC_MAGIC_JOIN_ACK, _PeerRecord
        # Register a non-loopback peer holding ID 9901
        with host_vc._lock:
            host_vc._peers[9901] = _PeerRecord(
                peer_id=9901,
                nickname="OriginalPeer",
                device_model="Pixel",
                platform="android",
                ip="10.99.88.77",
                addr=("10.99.88.77", 45000),
                is_host=False,
                last_seen=time.monotonic(),
            )
        # Now a loopback peer (different IP: 127.0.0.1) attempts JOIN claiming peer_id=9901
        hijack_room = discover_rooms(port=vc_port, timeout=0.45, explicit_host="127.0.0.1")[0]
        hijack_join = encode_ctrl_packet(
            VC_MAGIC_JOIN,
            {
                "room_name": "pc-lounge",
                "proof": make_password_proof("pc-lounge", "pw42", hijack_room.nonce),
                "peer_id": 9901,
                "nickname": "NewLoopbackPeer",
                "platform": "windows",
            },
        )
        hijack_sock.settimeout(1.0)
        hijack_sock.sendto(hijack_join, ("127.0.0.1", vc_port))
        ack_raw, _ = hijack_sock.recvfrom(8192)
        parsed_ack = decode_ctrl_packet(ack_raw)
        assert parsed_ack and parsed_ack[0] == VC_MAGIC_JOIN_ACK
        ack_payload = parsed_ack[1]
        assert ack_payload["ok"] is True
        reassigned_id = int(ack_payload.get("peer_id") or 0)
        assert reassigned_id > 1 and reassigned_id != 9901, reassigned_id
        # Original peer 9901 must remain untouched
        assert host_vc._peers[9901].nickname == "OriginalPeer"
        assert host_vc._peers[9901].ip == "10.99.88.77"
        assert host_vc._peers[reassigned_id].nickname == "NewLoopbackPeer"
        # Clean up synthetic peer 9901 and reassigned peer
        with host_vc._lock:
            host_vc._peers.pop(9901, None)
            host_vc._peers.pop(reassigned_id, None)
    finally:
        hijack_sock.close()

    # Verify VoiceChatManager client join_room adopts host-reassigned peer_id from JOIN_ACK
    import phonemic.voicechat as vc_mod
    d_re = tempfile.mkdtemp()
    cfg_re = ConfigManager(os.path.join(d_re, "re.json"))
    cfg_re.data["voicechat"]["nickname"] = "ReassignedClient"
    re_cli = VoiceChatManager(cfg_re, sd_module=fake_sd)
    with host_vc._lock:
        host_vc._peers[5555] = _PeerRecord(
            peer_id=5555, nickname="HeldByOtherIP", device_model="PC",
            platform="linux", ip="10.88.77.66", addr=("10.88.77.66", 45001),
            is_host=False, last_seen=time.monotonic(),
        )
    orig_randbits = vc_mod.secrets.randbits
    try:
        seq_ids = iter([5555, 778899])
        vc_mod.secrets.randbits = lambda bits: next(seq_ids, orig_randbits(bits))
        ok_ra, msg_ra = re_cli.join_room("pc-lounge", password="pw42", explicit_host="127.0.0.1", port=vc_port)
        assert ok_ra, msg_ra
        snap_ra = re_cli.snapshot()
        assert snap_ra.self_peer_id == 778899, snap_ra.self_peer_id
        assert any(p.is_self and p.peer_id == 778899 for p in snap_ra.peers)
    finally:
        vc_mod.secrets.randbits = orig_randbits
        re_cli.shutdown()
        with host_vc._lock:
            host_vc._peers.pop(5555, None)
            host_vc._peers.pop(778899, None)

    # A3: Forged LEAVE from non-host port/IP or mismatched room_id/token must NOT disconnect client
    forged_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        forged_sock.sendto(encode_ctrl_packet(VC_MAGIC_LEAVE, {"reason": "forged!"}), cli_vc._sock.getsockname())
        time.sleep(0.06)
        assert cli_vc.snapshot().in_room is True, "Client disconnected on forged LEAVE from wrong source port"
    finally:
        forged_sock.close()

    # Forged LEAVE sent even from same socket address if room_id or room_token disagrees must also be ignored
    cli_dst = cli_vc._sock.getsockname()
    host_vc._sock.sendto(
        encode_ctrl_packet(VC_MAGIC_LEAVE, {"room_id": "wrong-room", "reason": "bad-id"}),
        cli_dst,
    )
    host_vc._sock.sendto(
        encode_ctrl_packet(VC_MAGIC_LEAVE, {"room_token": "0000000000000000", "reason": "bad-tok"}),
        cli_dst,
    )
    time.sleep(0.06)
    assert cli_vc.snapshot().in_room is True, "Client disconnected on LEAVE with mismatched room_id/room_token"

    # Real host kick still disconnects cli_vc
    cli_pid = cli_vc.snapshot().self_peer_id
    assert host_vc.kick_peer(cli_pid, reason="Kicked in test") is True
    deadline = time.monotonic() + 1.5
    while cli_vc.snapshot().in_room and time.monotonic() < deadline:
        time.sleep(0.02)
    assert cli_vc.snapshot().in_room is False and "Kicked in test" in cli_vc.snapshot().status_text

    # Rejoin and verify real host close still disconnects client
    ok_rejoin, msg_rejoin = cli_vc.join_room("pc-lounge", password="pw42", explicit_host="127.0.0.1", port=vc_port)
    assert ok_rejoin, msg_rejoin
    host_vc.leave_room()
    deadline = time.monotonic() + 1.5
    while cli_vc.snapshot().in_room and time.monotonic() < deadline:
        time.sleep(0.02)
    assert cli_vc.snapshot().in_room is False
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


# 4. C1 Security: PBKDF2 KAT vectors, single-use nonce + retry_auth recovery, PMVA/PMVP/PMVL MAC + cseq replay & v1<->v2 relay
kat_mk = derive_vc_master_key("room-kat", "pw-kat-123", "0123456789abcdef", 10000)
assert kat_mk.hex() == "88b40ac61edd6cde6455d147583cb5a1c78cd8676787226e9c7f050a0b567adb"
assert make_password_proof_v2(kat_mk, "room-kat", "fedcba9876543210") == "c158638929b217f5c40188c9ca5dea68a25d3bac695b5cf8d5da65ab4ebe3300"
kat_tok = bytes.fromhex("a1b2c3d4e5f60708")
kat_sk = derive_vc_session_key(kat_mk, kat_tok)
assert kat_sk.hex() == "e871476928a8cf7dc3a0fb63af8e9ef3c9aee193de2020f23e17dcc6a31600f6"
kat_pkt = pack_vc_audio(kat_tok, 42, 7, b"\x01\x02\x03\x04", session_key=kat_sk)
assert kat_pkt[-16:].hex() == "afddab7c8894e1a71ea581eb71ca485b"
assert verify_vc_audio_mac(kat_pkt, kat_sk) is True
assert verify_vc_audio_mac(kat_pkt[:-1] + bytes([kat_pkt[-1] ^ 0xFF]), kat_sk) is False
assert unpack_vc_audio(kat_pkt)[6] == b"\x01\x02\x03\x04"
assert strip_vc_audio_mac(kat_pkt)[-4:] == b"\x01\x02\x03\x04"
assert _hmac_tag16(kat_sk, canonical_pmvp_client("a1b2c3d4e5f60708", 42, 3, False, "Ali")).hex() == "aea41fd3f1dc253e39ef31e4067e51e6"
assert _hmac_tag16(kat_sk, canonical_pmvp_host("rm1", 5, True, [{"peer_id": 1}, {"peer_id": 42}], 42)).hex() == "df26cfec6bb52ddbd6081903b818562a"
assert _hmac_tag16(kat_sk, canonical_pmvl_host("rm1", 6, 42, True, "kicked!")).hex() == "fed55f7fd9042edbe8d1842db356a256"

d_c1 = tempfile.mkdtemp()
cfg_h1 = ConfigManager(os.path.join(d_c1, "h1.json"))
cfg_c1 = ConfigManager(os.path.join(d_c1, "c1.json"))
h1 = VoiceChatManager(cfg_h1, sd_module=fake_sd)
c1 = VoiceChatManager(cfg_c1, sd_module=fake_sd)
p_c1 = _free_udp_port()
try:
    ok_h, msg_h = h1.create_room("c1-vault", password="top-secret-pass", visible=True, port=p_c1)
    assert ok_h, msg_h
    rooms_c1 = discover_rooms(port=p_c1, timeout=0.5, explicit_host="127.0.0.1")
    assert len(rooms_c1) == 1 and rooms_c1[0].proto_version == 2 and rooms_c1[0].kdf_salt and rooms_c1[0].kdf_iter == VC_KDF_ITERATIONS

    # Wrong password burns client's nonce; stale-nonce retry_auth recovers transparently on valid join
    ok_w, _ = c1.join_room("c1-vault", password="wrong", explicit_host="127.0.0.1", port=p_c1, target_room=rooms_c1[0])
    assert ok_w is False
    stale_room = DiscoveredRoom(
        room_id=rooms_c1[0].room_id, room_name=rooms_c1[0].room_name, has_password=True, is_visible=True,
        nonce="0000deadbeef0000", host_name=rooms_c1[0].host_name, host_device=rooms_c1[0].host_device,
        host_platform=rooms_c1[0].host_platform, host_ip="127.0.0.1", port=p_c1,
        proto_version=2, kdf_salt=rooms_c1[0].kdf_salt, kdf_iter=rooms_c1[0].kdf_iter,
    )
    ok_ok, msg_ok = c1.join_room("c1-vault", password="top-secret-pass", explicit_host="127.0.0.1", port=p_c1, target_room=stale_room)
    assert ok_ok, f"retry_auth should have recovered from stale nonce: {msg_ok}"

    # Tampered PMVA audio for v2 peer is dropped; tampered or replayed PMVP/PMVL is dropped
    c1_pid = c1.snapshot().self_peer_id
    h1_tok_hex = h1._room_token.hex()
    bad_audio = bytearray(pack_vc_audio(h1._room_token, c1_pid, 1, f_loud, session_key=c1._session_key))
    bad_audio[-1] ^= 0xAA
    assert h1._peers[c1_pid].last_audio_at == 0.0
    c1._sock.sendto(bytes(bad_audio), ("127.0.0.1", p_c1))
    time.sleep(0.05)
    assert h1._peers[c1_pid].last_audio_at == 0.0
    # Tampered PMVP nickname update is ignored, and stale cseq replay is ignored
    good_cseq = 500
    good_pmvp = sign_ctrl_payload(
        VC_MAGIC_PEER_SYNC,
        {"room_token": h1_tok_hex, "peer_id": c1_pid, "cseq": good_cseq, "muted": False, "nickname": "LegitNick"},
        c1._session_key,
        canonical_pmvp_client(h1_tok_hex, c1_pid, good_cseq, False, "LegitNick"),
    )
    c1._sock.sendto(good_pmvp, ("127.0.0.1", p_c1))
    time.sleep(0.05)
    assert h1._peers[c1_pid].nickname == "LegitNick"
    bad_pmvp = encode_ctrl_packet(
        VC_MAGIC_PEER_SYNC,
        {"room_token": h1_tok_hex, "peer_id": c1_pid, "cseq": 501, "muted": False, "nickname": "EvilNick", "auth": "00" * 16},
    )
    c1._sock.sendto(bad_pmvp, ("127.0.0.1", p_c1))
    replay_pmvp = sign_ctrl_payload(
        VC_MAGIC_PEER_SYNC,
        {"room_token": h1_tok_hex, "peer_id": c1_pid, "cseq": 499, "muted": False, "nickname": "ReplayNick"},
        c1._session_key,
        canonical_pmvp_client(h1_tok_hex, c1_pid, 499, False, "ReplayNick"),
    )
    c1._sock.sendto(replay_pmvp, ("127.0.0.1", p_c1))
    time.sleep(0.05)
    assert h1._peers[c1_pid].nickname == "LegitNick"

    # Mixed v1 <-> v2 relay: legacy v1 peer receives stripped v1 audio (no MAC tail), while v2 client gets signed v2 audio
    v1_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    v1_sock.bind(("127.0.0.1", 0))
    v1_sock.settimeout(1.0)
    try:
        r_v1 = discover_rooms(port=p_c1, timeout=0.45, explicit_host="127.0.0.1")[0]
        v1_sock.sendto(encode_ctrl_packet(VC_MAGIC_JOIN, {
            "room_name": "c1-vault", "proof": make_password_proof("c1-vault", "top-secret-pass", r_v1.nonce),
            "peer_id": 4444, "nickname": "LegacyV1", "platform": "android",
        }), ("127.0.0.1", p_c1))
        # Drain JOIN_ACK + initial sync
        for _ in range(3):
            try:
                ack_raw, _ = v1_sock.recvfrom(4096)
                if ack_raw.startswith(VC_MAGIC_JOIN_ACK):
                    break
            except socket.timeout:
                break
        # Drain pending packets on v1_sock, then c1 sends a v2 authenticated audio frame
        v1_sock.settimeout(0.05)
        while True:
            try:
                v1_sock.recvfrom(4096)
            except socket.timeout:
                break
        v1_sock.settimeout(1.0)
        v2_audio = pack_vc_audio(h1._room_token, c1_pid, 99, f_loud, session_key=c1._session_key)
        c1._sock.sendto(v2_audio, ("127.0.0.1", p_c1))
        relayed = None
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            pkt_r, _ = v1_sock.recvfrom(4096)
            if pkt_r.startswith(b"PMVA"):
                relayed = pkt_r
                break
        assert relayed is not None
        dec = unpack_vc_audio(relayed)
        assert dec is not None and (dec[5] & AUDIO_FLAG_AUTH_MAC) == 0 and dec[6] == f_loud
        assert len(relayed) == 24 + len(f_loud)
    finally:
        v1_sock.close()
finally:
    c1.shutdown()
    h1.shutdown()
print("   PASS vc_c1_v2_security_and_v1_compat")

