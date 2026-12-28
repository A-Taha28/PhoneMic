"""Dynamic & permanent firewall port management for PhoneMic Receiver.

Supports:
- Linux `firewalld`: runtime-only rules (no `--permanent`) that vanish on close or reload;
  permanent rules when `always_open=True`.
- Linux `ufw`: tagged rules (`comment PhoneMic-dynamic`) tracked and removed only if opened
  by this process; permanent rules when `always_open=True`.
- Windows Defender Firewall: distinct `PhoneMic Dynamic (...)` rule names when dynamic,
  `PhoneMic Receiver (...)` when permanent.

Safety guarantees:
1. Never removes a pre-existing permanent rule opened by the user or installer.
2. Never uses `shell=True` on Linux; all ports are strictly validated ints in [1, 65535].
3. Auto-open/auto-close at startup/exit are strictly non-interactive so headless sessions
   or desktop launches never hang waiting for a password dialog.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass

IS_WIN = sys.platform.startswith("win")
IS_LINUX = sys.platform.startswith("linux")

DYNAMIC_TAG = "PhoneMic-dynamic"
PERMANENT_TAG = "PhoneMic"
_LOCAL_FIREWALL_REMOTE_IPS = "LocalSubnet,192.168.42.0/24,192.168.137.0/24"


@dataclass(frozen=True)
class FirewallResult:
    ok: bool
    backend: str
    dynamic: bool
    message: str
    changed: bool = False


def validate_port(port):
    val = int(port)
    if not (1 <= val <= 65535):
        raise ValueError(f"Port must be 1..65535, got {port!r}")
    return val


def _run_silent(cmd, timeout=2.5):
    try:
        kwargs = {
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "stdin": subprocess.DEVNULL,
            "timeout": timeout,
        }
        if IS_WIN:
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        return subprocess.run(cmd, **kwargs)
    except Exception:
        return None


def dynamic_rule_names(port):
    p = validate_port(port)
    return [
        f"PhoneMic Dynamic (UDP {p})",
        f"PhoneMic Dynamic (UDP {p}) Public",
        f"PhoneMic Dynamic (TCP {p})",
        f"PhoneMic Dynamic (TCP {p}) Public",
    ]


def permanent_rule_names(port):
    p = validate_port(port)
    return [
        f"PhoneMic Receiver (UDP {p})",
        f"PhoneMic Receiver (TCP {p})",
    ]


# ==============================================================================
# PURE COMMAND BUILDERS (unit-tested offline without root or firewall daemon)
# ==============================================================================
def build_firewalld_commands(port, action="open", dynamic=True):
    """Return list of argv lists for `firewall-cmd`."""
    p = validate_port(port)
    if action == "open":
        cmds = [[
            "firewall-cmd",
            f"--add-port={p}/udp",
            f"--add-port={p}/tcp",
        ]]
        if not dynamic:
            cmds[0].append("--permanent")
            cmds.append(["firewall-cmd", "--reload"])
        return cmds
    if action == "close":
        cmds = [[
            "firewall-cmd",
            f"--remove-port={p}/udp",
            f"--remove-port={p}/tcp",
        ]]
        if not dynamic:
            cmds[0].append("--permanent")
            cmds.append(["firewall-cmd", "--reload"])
        return cmds
    raise ValueError(f"Unknown action: {action!r}")


def build_ufw_commands(port, action="open", dynamic=True):
    """Return list of argv lists for `ufw`."""
    p = validate_port(port)
    tag = DYNAMIC_TAG if dynamic else PERMANENT_TAG
    if action == "open":
        return [
            ["ufw", "allow", f"{p}/udp", "comment", tag],
            ["ufw", "allow", f"{p}/tcp", "comment", tag],
        ]
    if action == "close":
        return [
            ["ufw", "delete", "allow", f"{p}/udp"],
            ["ufw", "delete", "allow", f"{p}/tcp"],
        ]
    raise ValueError(f"Unknown action: {action!r}")


def build_windows_netsh_commands(port, action="open", dynamic=True, local_only=True, exe_path=None):
    """Return list of `netsh` command strings for Windows Defender Firewall."""
    p = validate_port(port)
    prefix = "PhoneMic Dynamic" if dynamic else "PhoneMic Receiver"
    cmds = []
    for proto in ("UDP", "TCP"):
        name = f"{prefix} ({proto} {p})"
        pub_name = f"{name} Public"
        cmds.append(f'netsh advfirewall firewall delete rule name="{name}" >nul 2>&1')
        cmds.append(f'netsh advfirewall firewall delete rule name="{pub_name}" >nul 2>&1')
        if action == "open":
            if local_only:
                cmds.append(
                    f'netsh advfirewall firewall add rule name="{name}" dir=in action=allow '
                    f'protocol={proto} localport={p} profile=private,domain enable=yes'
                )
                cmds.append(
                    f'netsh advfirewall firewall add rule name="{pub_name}" dir=in action=allow '
                    f'protocol={proto} localport={p} profile=public '
                    f'remoteip={_LOCAL_FIREWALL_REMOTE_IPS} enable=yes'
                )
            else:
                cmds.append(
                    f'netsh advfirewall firewall add rule name="{name}" dir=in action=allow '
                    f'protocol={proto} localport={p} profile=any enable=yes'
                )
    if action == "open" and not dynamic and exe_path:
        cmds.append('netsh advfirewall firewall delete rule name="PhoneMic Receiver App" >nul 2>&1')
        cmds.append('netsh advfirewall firewall delete rule name="PhoneMic Receiver App Public" >nul 2>&1')
        if local_only:
            cmds.append(
                f'netsh advfirewall firewall add rule name="PhoneMic Receiver App" dir=in action=allow '
                f'program="{exe_path}" profile=private,domain enable=yes'
            )
            cmds.append(
                f'netsh advfirewall firewall add rule name="PhoneMic Receiver App Public" dir=in action=allow '
                f'program="{exe_path}" profile=public '
                f'remoteip={_LOCAL_FIREWALL_REMOTE_IPS} enable=yes'
            )
        else:
            cmds.append(
                f'netsh advfirewall firewall add rule name="PhoneMic Receiver App" dir=in action=allow '
                f'program="{exe_path}" profile=any enable=yes'
            )
    return cmds


def parse_ufw_port_state(ufw_status_text, port):
    """Inspect `ufw status` output -> `(has_udp, has_tcp, is_dynamic_tagged)`.

    Pure helper so tests can verify we never delete a user's permanent rule.
    """
    p = str(validate_port(port))
    text = ufw_status_text or ""
    if "inactive" in text.lower():
        return False, False, False
    has_udp = False
    has_tcp = False
    is_dyn = False
    port_re = re.compile(rf"^\s*{re.escape(p)}(?:/(udp|tcp))?\s+ALLOW\b", re.I)
    for line in text.splitlines():
        m = port_re.match(line)
        if not m:
            continue
        proto = (m.group(1) or "both").lower()
        if proto in ("udp", "both"):
            has_udp = True
        if proto in ("tcp", "both"):
            has_tcp = True
        if DYNAMIC_TAG.lower() in line.lower():
            is_dyn = True
    return has_udp, has_tcp, is_dyn


def detect_linux_backend(which=shutil.which, runner=_run_silent):
    """Return `'firewalld'`, `'ufw'`, or `'none'`."""
    if which("firewall-cmd"):
        st = runner(["systemctl", "is-active", "--quiet", "firewalld"], timeout=2.0)
        if st is not None and st.returncode == 0:
            return "firewalld"
    if which("ufw"):
        st = runner(["systemctl", "is-active", "--quiet", "ufw"], timeout=2.0)
        if st is not None and st.returncode == 0:
            return "ufw"
    return "none"


def _linux_port_open(backend, port, permanent=False, runner=_run_silent):
    p = validate_port(port)
    if backend == "firewalld":
        base = ["firewall-cmd"]
        if permanent:
            base.append("--permanent")
        u = runner([*base, f"--query-port={p}/udp"], timeout=2.0)
        t = runner([*base, f"--query-port={p}/tcp"], timeout=2.0)
        if u and t:
            return (u.returncode == 0 and t.returncode == 0), False
        return None, False
    if backend == "ufw":
        res = runner(["ufw", "status"], timeout=2.0)
        if res and res.returncode == 0:
            hu, ht, is_dyn = parse_ufw_port_state(res.stdout or "", p)
            return (hu and ht), is_dyn
        return None, False
    return True, False


def _is_root():
    if IS_WIN:
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return hasattr(os, "geteuid") and os.geteuid() == 0


def _run_linux_privileged(cmds, interactive=False, which=shutil.which, runner=_run_silent):
    """Execute argv command lists via root, `sudo -n`, or (when interactive) `pkexec`.

    Returns `(ok: bool, err_message: str)`.
    """
    if _is_root():
        for argv in cmds:
            r = runner(argv, timeout=5.0)
            if not r or r.returncode != 0:
                return False, (r.stderr or r.stdout or f"{argv[0]} failed").strip() if r else f"{argv[0]} failed"
        return True, ""

    sudo = which("sudo")
    if sudo:
        # Try non-interactive sudo first (works if user has NOPASSWD sudoers rule)
        ok_all = True
        last_err = ""
        for argv in cmds:
            r = runner([sudo, "-n", *argv], timeout=5.0)
            if not r or r.returncode != 0:
                ok_all = False
                last_err = (r.stderr or r.stdout or "").strip() if r else "sudo failed"
                break
        if ok_all:
            return True, ""
        if not interactive:
            return False, last_err or "Passwordless sudo or polkit rule not configured."

    if interactive:
        pkexec = which("pkexec")
        if pkexec:
            for argv in cmds:
                # Resolve full path for pkexec polkit matching
                exe = which(argv[0]) or argv[0]
                try:
                    r = subprocess.run(
                        [pkexec, exe, *argv[1:]],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=30.0,
                    )
                except Exception as exc:
                    return False, str(exc)
                if r.returncode != 0:
                    return False, (r.stderr or r.stdout or "Authorization cancelled.").strip()
            return True, ""
        return False, "Neither sudo nor pkexec is available for firewall changes."

    # Non-interactive direct attempt (works on firewalld with polkit rule allowing active wheel users)
    for argv in cmds:
        r = runner(argv, timeout=3.0)
        if not r or r.returncode != 0:
            err = (r.stderr or r.stdout or "").strip() if r else "permission denied"
            return False, err or "Authorization required for automatic firewall control."
    return True, ""


def open_port(port, dynamic=True, interactive=False, local_only=True, which=shutil.which, runner=_run_silent):
    """Open UDP & TCP `port` in the host firewall. Returns `FirewallResult`."""
    p = validate_port(port)
    if IS_LINUX:
        backend = detect_linux_backend(which=which, runner=runner)
        if backend == "none":
            return FirewallResult(True, "none", dynamic, f"No active ufw/firewalld blocking port {p}.", changed=False)
        already_perm, _ = _linux_port_open(backend, p, permanent=True, runner=runner)
        if already_perm:
            return FirewallResult(True, backend, False, f"Port {p} is already permanently open in {backend}.", changed=False)
        if dynamic:
            already_rt, _ = _linux_port_open(backend, p, permanent=False, runner=runner)
            if already_rt:
                return FirewallResult(True, backend, False, f"Port {p} is already open in {backend}.", changed=False)
        cmds = build_firewalld_commands(p, "open", dynamic=dynamic) if backend == "firewalld" else build_ufw_commands(p, "open", dynamic=dynamic)
        ok, err = _run_linux_privileged(cmds, interactive=interactive, which=which, runner=runner)
        if ok:
            mode = "temporarily" if dynamic else "permanently"
            return FirewallResult(True, backend, dynamic, f"Opened {p}/udp and {p}/tcp {mode} in {backend}.", changed=True)
        return FirewallResult(False, backend, dynamic, err, changed=False)

    if IS_WIN:
        exe = sys.executable if (not dynamic and getattr(sys, "frozen", False)) else None
        cmds = build_windows_netsh_commands(p, "open", dynamic=dynamic, local_only=local_only, exe_path=exe)
        if _is_root():
            for line in cmds:
                subprocess.run(line, shell=True, capture_output=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
            mode = "temporarily" if dynamic else "permanently"
            return FirewallResult(True, "windows", dynamic, f"Opened port {p} {mode} in Windows Firewall.", changed=True)
        if not interactive:
            return FirewallResult(False, "windows", dynamic, "Dynamic firewall rules on Windows require Administrator rights.", changed=False)
        bat = os.path.join(tempfile.gettempdir(), "phonemic_firewall_dyn.bat" if dynamic else "phonemic_firewall.bat")
        try:
            with open(bat, "w", encoding="utf-8", errors="replace") as f:
                f.write("@echo off\r\n" + "\r\n".join(cmds) + "\r\n")
            import ctypes
            rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", bat, None, None, 0)
            if rc > 32:
                return FirewallResult(True, "windows", dynamic, "Approve the Windows prompt to finish configuring the firewall.", changed=True)
            return FirewallResult(False, "windows", dynamic, "Administrator approval was declined.", changed=False)
        except Exception as exc:
            return FirewallResult(False, "windows", dynamic, f"Firewall configuration failed: {exc}", changed=False)

    return FirewallResult(True, "none", dynamic, "Host firewall management not needed on this OS.", changed=False)


def close_port(port, dynamic=True, interactive=False, which=shutil.which, runner=_run_silent):
    """Close UDP & TCP `port` in the host firewall. Returns `FirewallResult`."""
    p = validate_port(port)
    if IS_LINUX:
        backend = detect_linux_backend(which=which, runner=runner)
        if backend == "none":
            return FirewallResult(True, "none", dynamic, "No active ufw/firewalld to close.", changed=False)
        if backend == "ufw" and dynamic:
            res = runner(["ufw", "status"], timeout=2.0)
            if res and res.returncode == 0:
                hu, ht, is_dyn = parse_ufw_port_state(res.stdout or "", p)
                if not (hu or ht):
                    return FirewallResult(True, backend, dynamic, f"Port {p} is already closed in ufw.", changed=False)
                if not is_dyn:
                    return FirewallResult(True, backend, dynamic, f"Kept user permanent ufw rule for port {p}.", changed=False)
        cmds = build_firewalld_commands(p, "close", dynamic=dynamic) if backend == "firewalld" else build_ufw_commands(p, "close", dynamic=dynamic)
        ok, err = _run_linux_privileged(cmds, interactive=interactive, which=which, runner=runner)
        if ok:
            return FirewallResult(True, backend, dynamic, f"Closed {p}/udp and {p}/tcp in {backend}.", changed=True)
        return FirewallResult(False, backend, dynamic, err, changed=False)

    if IS_WIN:
        cmds = build_windows_netsh_commands(p, "close", dynamic=dynamic)
        if _is_root():
            for line in cmds:
                subprocess.run(line, shell=True, capture_output=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
            return FirewallResult(True, "windows", dynamic, f"Closed port {p} in Windows Firewall.", changed=True)
        if not interactive:
            return FirewallResult(False, "windows", dynamic, "Closing Windows Firewall rules requires Administrator rights.", changed=False)
        bat = os.path.join(tempfile.gettempdir(), "phonemic_firewall_close.bat")
        try:
            with open(bat, "w", encoding="utf-8", errors="replace") as f:
                f.write("@echo off\r\n" + "\r\n".join(cmds) + "\r\n")
            import ctypes
            rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", bat, None, None, 0)
            return FirewallResult(rc > 32, "windows", dynamic, "Approve the Windows prompt to close dynamic rules.", changed=(rc > 32))
        except Exception as exc:
            return FirewallResult(False, "windows", dynamic, str(exc), changed=False)

    return FirewallResult(True, "none", dynamic, "No firewall rule to close.", changed=False)


class FirewallSessionManager:
    """Tracks ports dynamically opened by THIS running process and closes them cleanly on exit."""

    def __init__(self, opener=open_port, closer=close_port, log=None):
        self._opener = opener
        self._closer = closer
        self._log = log or (lambda _msg: None)
        self._lock = threading.Lock()
        self._opened_ports = {}   # port -> backend name

    def active_dynamic_ports(self):
        with self._lock:
            return sorted(self._opened_ports.keys())

    def on_start(self, port, always_open=False, interactive=False):
        p = validate_port(port)
        if always_open:
            self._log(f"Firewall mode: always open (skipping dynamic open for port {p}).")
            return FirewallResult(True, "policy", False, f"Always-open mode enabled for port {p}.", changed=False)
        res = self._opener(p, dynamic=True, interactive=interactive)
        if res.ok and res.changed and res.dynamic:
            with self._lock:
                self._opened_ports[p] = res.backend
            self._log(res.message)
        elif not res.ok:
            self._log(f"Dynamic firewall open skipped: {res.message}")
        return res

    def on_port_changed(self, old_port, new_port, always_open=False):
        old_p = validate_port(old_port)
        new_p = validate_port(new_port)
        if old_p == new_p:
            return None
        with self._lock:
            was_ours = self._opened_ports.pop(old_p, None)
        if was_ours is not None:
            cres = self._closer(old_p, dynamic=True, interactive=False)
            self._log(cres.message)
        return self.on_start(new_p, always_open=always_open, interactive=False)

    def on_always_open_changed(self, port, always_open, interactive=False):
        p = validate_port(port)
        if always_open:
            # Stop tracking so exit won't close the port.
            with self._lock:
                self._opened_ports.pop(p, None)
            if interactive:
                return self._opener(p, dynamic=False, interactive=True)
            return FirewallResult(True, "policy", False, f"Port {p} will stay open when PhoneMic exits.", changed=False)
        # Switched back to dynamic mode: ensure port is tracked if we open it now.
        return self.on_start(p, always_open=False, interactive=interactive)

    def on_exit(self):
        with self._lock:
            ports = list(self._opened_ports.keys())
            self._opened_ports.clear()
        results = []
        for p in ports:
            try:
                res = self._closer(p, dynamic=True, interactive=False)
                self._log(res.message)
                results.append(res)
            except Exception as exc:
                self._log(f"Failed to close dynamic firewall port {p}: {exc}")
        return results
