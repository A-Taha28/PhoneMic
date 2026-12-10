"""Local network enumeration and PMD0 -> PMA1 PC receiver discovery."""

from __future__ import annotations

import ipaddress
import re
import socket
import subprocess
import threading
import time
from dataclasses import dataclass

from .protocol import DEFAULT_PORT, DISCOVERY_PROBE, DISCOVERY_QUERY, DISCOVERY_REPLY_PREFIX

USB_TETHER_CANDIDATES = (
    "192.168.42.129",
    "192.168.42.1",
    "192.168.42.2",
    "192.168.42.3",
    "192.168.42.255",
    "192.168.137.1",
    "192.168.137.255",
    "127.0.0.1",
)

WIFI_COMMON_CANDIDATES = (
    "192.168.1.1",
    "192.168.0.1",
    "192.168.43.1",
)


@dataclass(frozen=True)
class NetworkInterfaceInfo:
    name: str
    ip: str
    prefix_len: int
    broadcast: str | None
    subnet_prefix: str | None
    kind: str  # "usb", "wifi", "hotspot", "vpn", "lan"

    @property
    def is_usb(self) -> bool:
        return self.kind == "usb" or self.ip.startswith("192.168.42.")


@dataclass(frozen=True)
class DiscoveredReceiver:
    ip: str
    port: int
    version: str
    raw_reply: str
    rtt_ms: float
    source_ip: str


def _classify_iface(name: str, ip: str) -> str:
    low = (name or "").lower()
    if any(k in low for k in ("rndis", "usb", "ncm", "eth")) and (ip.startswith("192.168.42.") or "usb" in low or "rndis" in low):
        return "usb"
    if ip.startswith("192.168.42.") or ip.startswith("192.168.137."):
        return "usb"
    if any(k in low for k in ("tun", "tap", "wg", "tailscale", "ppp")):
        return "vpn"
    if any(k in low for k in ("ap", "softap", "swlan")):
        return "hotspot"
    if any(k in low for k in ("wlan", "wl", "wifi")):
        return "wifi"
    return "lan"


def _parse_ip_addr_output(output: str) -> list[NetworkInterfaceInfo]:
    results: list[NetworkInterfaceInfo] = []
    seen: set[tuple[str, str]] = set()
    pattern = re.compile(r"^\d+:\s+([^\s:]+)\s+inet\s+(\d+\.\d+\.\d+\.\d+)/(\d+)(?:.*?\sbrd\s+(\d+\.\d+\.\d+\.\d+))?")
    for line in output.splitlines():
        m = pattern.search(line.strip())
        if not m:
            continue
        name, ip, plen_s, brd = m.group(1), m.group(2), m.group(3), m.group(4)
        if ip.startswith("127."):
            continue
        plen = int(plen_s)
        try:
            net = ipaddress.IPv4Interface(f"{ip}/{plen}").network
            calc_brd = str(net.broadcast_address) if plen < 31 else None
        except Exception:
            calc_brd = None
        broadcast = brd or calc_brd
        parts = ip.split(".")
        subnet_prefix = ".".join(parts[:3]) if len(parts) == 4 and plen <= 24 else None
        key = (name, ip)
        if key in seen:
            continue
        seen.add(key)
        results.append(
            NetworkInterfaceInfo(
                name=name,
                ip=ip,
                prefix_len=plen,
                broadcast=broadcast,
                subnet_prefix=subnet_prefix,
                kind=_classify_iface(name, ip),
            )
        )
    return results


def get_local_interfaces() -> list[NetworkInterfaceInfo]:
    """Enumerate active non-loopback IPv4 interfaces on Termux/Linux without external packages."""
    try:
        proc = subprocess.run(
            ["ip", "-4", "-o", "addr", "show", "up"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            parsed = _parse_ip_addr_output(proc.stdout)
            if parsed:
                return parsed
    except Exception:
        pass

    # Fallback: determine primary outbound local IP via UDP connect (no packets sent)
    out: list[NetworkInterfaceInfo] = []
    for target in ("192.168.1.1", "8.8.8.8"):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect((target, 9))
            ip = s.getsockname()[0]
            s.close()
            if ip and not ip.startswith("127."):
                prefix = ".".join(ip.split(".")[:3])
                out.append(
                    NetworkInterfaceInfo(
                        name="default",
                        ip=ip,
                        prefix_len=24,
                        broadcast=f"{prefix}.255",
                        subnet_prefix=prefix,
                        kind=_classify_iface("default", ip),
                    )
                )
                break
        except Exception:
            pass
    return out


def _is_valid_unicast_ipv4(ip: str | None) -> bool:
    if not ip:
        return False
    if ip.startswith("127.") or ip in ("0.0.0.0", "255.255.255.255"):
        return False
    try:
        addr = ipaddress.IPv4Address(ip)
        return not addr.is_multicast and not addr.is_unspecified
    except ValueError:
        return False


def _parse_reply(text: str, sender_ip: str, prefer_usb: bool) -> tuple[str, str] | None:
    if not text.startswith(DISCOVERY_REPLY_PREFIX.decode("ascii")):
        return None
    parts = text.strip().split()
    version = parts[1] if len(parts) >= 2 else "unknown"
    embedded = parts[2] if len(parts) >= 3 and _is_valid_unicast_ipv4(parts[2]) else None

    if prefer_usb:
        if sender_ip.startswith(("192.168.42.", "192.168.137.")):
            chosen = sender_ip
        elif embedded and embedded.startswith(("192.168.42.", "192.168.137.")):
            chosen = embedded
        else:
            chosen = sender_ip if _is_valid_unicast_ipv4(sender_ip) else (embedded or sender_ip)
    else:
        if _is_valid_unicast_ipv4(sender_ip) and not sender_ip.startswith("192.168.42."):
            chosen = sender_ip
        elif embedded and not embedded.startswith("192.168.42."):
            chosen = embedded
        else:
            chosen = sender_ip if _is_valid_unicast_ipv4(sender_ip) else (embedded or sender_ip)
    return chosen, version


def discover_receivers(
    port: int = DEFAULT_PORT,
    prefer_usb: bool = False,
    timeout: float = 3.0,
    sweep_subnets: bool = True,
    extra_targets: list[str] | tuple[str, ...] = (),
    stop_event: threading.Event | None = None,
    last_ip: str = "",
) -> list[DiscoveredReceiver]:
    """Send PMD0 / PM_DISCOVER probes and collect PMA1 replies from PhoneMic receivers."""
    port = int(port)
    clean_last_ip = str(last_ip or "").strip()
    nics = get_local_interfaces()
    targets: list[str] = []
    seen_targets: set[str] = set()

    def add_target(ip: str | None):
        if ip and ip not in seen_targets:
            seen_targets.add(ip)
            targets.append(ip)

    if _is_valid_unicast_ipv4(clean_last_ip):
        add_target(clean_last_ip)

    for t in extra_targets:
        add_target(t)

    if prefer_usb:
        for ip in USB_TETHER_CANDIDATES:
            add_target(ip)
    else:
        for ip in WIFI_COMMON_CANDIDATES:
            add_target(ip)

    add_target("255.255.255.255")
    for nic in nics:
        add_target(nic.broadcast)

    if not prefer_usb:
        for ip in USB_TETHER_CANDIDATES:
            add_target(ip)

    found: dict[str, DiscoveredReceiver] = {}
    found_lock = threading.Lock()
    done = threading.Event()
    started = time.monotonic()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.settimeout(0.2)

    def listener():
        while not done.is_set() and not (stop_event and stop_event.is_set()):
            try:
                data, addr = sock.recvfrom(256)
            except socket.timeout:
                continue
            except OSError:
                break
            text = data.decode("ascii", errors="ignore").strip()
            parsed = _parse_reply(text, addr[0], prefer_usb=prefer_usb)
            if not parsed:
                continue
            chosen_ip, version = parsed
            rtt_ms = (time.monotonic() - started) * 1000.0
            with found_lock:
                if chosen_ip not in found:
                    found[chosen_ip] = DiscoveredReceiver(
                        ip=chosen_ip,
                        port=port,
                        version=version,
                        raw_reply=text,
                        rtt_ms=rtt_ms,
                        source_ip=addr[0],
                    )

    t = threading.Thread(target=listener, daemon=True)
    t.start()

    def send_probe(ip: str):
        for pkt in (DISCOVERY_QUERY, DISCOVERY_PROBE):
            try:
                sock.sendto(pkt, (ip, port))
            except OSError:
                pass

    try:
        deadline = started + max(0.3, float(timeout))
        # Stage 1: Primary broadcasts and direct host IPs
        for ip in targets:
            if (stop_event and stop_event.is_set()) or time.monotonic() >= deadline:
                break
            send_probe(ip)

        # Stage 2: Fast /24 subnet sweep if nothing answered immediately
        if sweep_subnets and time.monotonic() < deadline:
            sweep_bases: list[tuple[str, int]] = []
            if prefer_usb:
                sweep_bases.append(("192.168.42", -1))
            for nic in nics:
                if not nic.subnet_prefix:
                    continue
                if prefer_usb and nic.subnet_prefix.startswith(("192.168.1", "192.168.0")):
                    continue
                my_host = int(nic.ip.split(".")[-1])
                sweep_bases.append((nic.subnet_prefix, my_host))

            for base, my_host in sweep_bases:
                with found_lock:
                    if found:
                        break
                for host_num in range(1, 255):
                    if (stop_event and stop_event.is_set()) or time.monotonic() >= deadline:
                        break
                    with found_lock:
                        if found:
                            break
                    if host_num == my_host:
                        continue
                    send_probe(f"{base}.{host_num}")
                    if host_num % 32 == 0:
                        time.sleep(0.003)

        # Stage 3: Wait remaining timeout window while re-pinging primary targets
        while time.monotonic() < deadline and not (stop_event and stop_event.is_set()):
            with found_lock:
                if found:
                    # Grace window so multiple receivers on the LAN can answer
                    time.sleep(min(0.30, max(0.0, deadline - time.monotonic())))
                    break
            for ip in targets[:8]:
                send_probe(ip)
            time.sleep(0.15)
    finally:
        done.set()
        try:
            sock.close()
        except OSError:
            pass
        t.join(timeout=0.5)

    with found_lock:
        items = list(found.values())

    def sort_key(r: DiscoveredReceiver):
        usb_hit = r.ip.startswith(("192.168.42.", "192.168.137.", "127."))
        pref_score = 0 if (usb_hit == prefer_usb) else 1
        parts = r.raw_reply.split()
        embedded = parts[2] if len(parts) >= 3 else ""
        genuine_score = 0 if (embedded and embedded == r.source_ip) else 1
        last_score = 0 if (clean_last_ip and r.ip == clean_last_ip) else 1
        return (pref_score, genuine_score, last_score, r.rtt_ms, r.ip)

    items.sort(key=sort_key)
    return items
