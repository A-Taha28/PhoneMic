"""Local Unix-domain IPC control socket for Linux Wayland/headless control.

Allows window managers and compositors (Hyprland, Sway, KDE, GNOME) to bind global
shortcuts to `phonemic-receiver --ctl toggle-mute` (or `ptt-down`, `ptt-up`,
`toggle-monitor`, `toggle-record`, `toggle-bypass`, `show`, `status`, `quit`)
without needing X11 key polling or root input-group permissions.

Security:
- Socket is created inside `$XDG_RUNTIME_DIR` (or a private 0700 tempdir fallback)
  with strict `0600` permissions so only the owning user can send commands.
- Commands are strictly allow-listed plain verbs with a small max payload size.
"""
import json
import os
import socket
import stat
import tempfile
import threading

ALLOWED_COMMANDS = frozenset({
    "show",
    "toggle-mute",
    "mute",
    "unmute",
    "ptt-down",
    "ptt-up",
    "toggle-monitor",
    "toggle-record",
    "toggle-bypass",
    "status",
    "quit",
})

_MAX_CMD_BYTES = 128


def default_socket_path():
    """Return the per-user Unix socket path for PhoneMic Receiver IPC."""
    xdg = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if xdg and os.path.isdir(xdg):
        return os.path.join(xdg, "phonemic-receiver.sock")
    uid = os.getuid() if hasattr(os, "getuid") else 0
    d = os.path.join(tempfile.gettempdir(), f"phonemic-{uid}")
    try:
        os.makedirs(d, mode=0o700, exist_ok=True)
        os.chmod(d, 0o700)
    except OSError:
        pass
    return os.path.join(d, "phonemic-receiver.sock")


def is_supported():
    return hasattr(socket, "AF_UNIX")


def send_command(cmd, socket_path=None, timeout=1.5):
    """Send a single IPC command to a running PhoneMic Receiver.

    Returns `(ok: bool, response: dict)`.
    """
    verb = str(cmd or "").strip().lower()
    if verb not in ALLOWED_COMMANDS:
        return False, {"ok": False, "error": f"Unknown command: {verb!r}. Valid: {', '.join(sorted(ALLOWED_COMMANDS))}"}
    if not is_supported():
        return False, {"ok": False, "error": "Unix domain sockets are not supported on this OS."}
    path = socket_path or default_socket_path()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(path)
            sock.sendall((verb + "\n").encode("utf-8"))
            chunks = []
            total = 0
            while total < 8192:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.append(data)
                total += len(data)
                if b"\n" in data:
                    break
        raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
        if not raw:
            return False, {"ok": False, "error": "Empty response from PhoneMic Receiver."}
        payload = json.loads(raw)
        return bool(payload.get("ok", False)), payload
    except FileNotFoundError:
        return False, {"ok": False, "error": "PhoneMic Receiver is not running (IPC socket not found)."}
    except ConnectionRefusedError:
        return False, {"ok": False, "error": "PhoneMic Receiver is not running (stale IPC socket)."}
    except Exception as exc:
        return False, {"ok": False, "error": str(exc)}


class IpcServer:
    """Lightweight threaded Unix-domain socket server dispatching allow-listed commands."""

    def __init__(self, handler, socket_path=None, log=None):
        self._handler = handler
        self.socket_path = socket_path or default_socket_path()
        self._log = log or (lambda _msg: None)
        self._sock = None
        self._thread = None
        self._stop = threading.Event()

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        if not is_supported() or self.running:
            return False
        path = self.socket_path
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        # Clean up stale socket file if it is actually a socket (never unlink arbitrary files)
        if os.path.exists(path):
            try:
                st = os.lstat(path)
                if stat.S_ISSOCK(st.st_mode):
                    os.unlink(path)
                else:
                    self._log(f"IPC path exists and is not a socket: {path}")
                    return False
            except OSError as exc:
                self._log(f"Could not prepare IPC socket: {exc}")
                return False

        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            old_umask = os.umask(0o177)
            try:
                srv.bind(path)
            finally:
                os.umask(old_umask)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            srv.listen(4)
            srv.settimeout(0.25)
        except OSError as exc:
            srv.close()
            self._log(f"Could not bind IPC socket {path}: {exc}")
            return False

        self._sock = srv
        self._stop.clear()
        self._thread = threading.Thread(target=self._serve, name="PM-IPC", daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()
        srv, self._sock = self._sock, None
        if srv is not None:
            try:
                srv.close()
            except OSError:
                pass
        t, self._thread = self._thread, None
        if t is not None and t is not threading.current_thread():
            t.join(timeout=1.0)
        path = self.socket_path
        if path and os.path.exists(path):
            try:
                st = os.lstat(path)
                if stat.S_ISSOCK(st.st_mode):
                    os.unlink(path)
            except OSError:
                pass

    def _serve(self):
        while not self._stop.is_set():
            srv = self._sock
            if srv is None:
                break
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self._handle_conn(conn)

    def _handle_conn(self, conn):
        try:
            with conn:
                conn.settimeout(1.0)
                data = conn.recv(_MAX_CMD_BYTES)
                verb = data.decode("utf-8", errors="replace").split("\n", 1)[0].strip().lower()
                if verb not in ALLOWED_COMMANDS:
                    resp = {"ok": False, "error": f"Unknown command: {verb!r}"}
                else:
                    try:
                        res = self._handler(verb)
                        if isinstance(res, dict):
                            resp = {"ok": True, **res}
                        else:
                            resp = {"ok": bool(res is not False), "command": verb}
                    except Exception as exc:
                        resp = {"ok": False, "error": str(exc)}
                conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
        except Exception:
            pass
