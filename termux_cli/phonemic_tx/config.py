"""XDG JSON configuration persistence for PhoneMic Termux CLI."""

from __future__ import annotations

import copy
import json
import os

from . import DEFAULT_PORT
from .protocol import normalize_format_name, resolve_sample_rate

DEFAULT_CONFIG = {
    "host": "",
    "port": DEFAULT_PORT,
    "transport": "udp",
    "connection": "wifi",
    "sample_rate": 48000,
    "format": "pcm16",
    "channels": 1,
    "gain_db": 0.0,
    "backend": "auto",
    "input_device": "",
    "auto_reconnect": True,
    "wakelock": True,
    "show_info": True,
    "meter_style": "spectrum",
    "color": True,
}


def default_config_path() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "phonemic-termux", "config.json")


class ConfigStore:
    """Loads and saves Termux CLI user settings safely."""

    def __init__(self, path: str | None = None):
        self.path = path or default_config_path()
        self.data = copy.deepcopy(DEFAULT_CONFIG)
        self.load_error = ""

    def load(self) -> dict:
        self.data = copy.deepcopy(DEFAULT_CONFIG)
        self.load_error = ""
        if not os.path.exists(self.path):
            return self.data
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            if not isinstance(raw, dict):
                raise ValueError("Configuration root must be a JSON object")
            for key, default_val in DEFAULT_CONFIG.items():
                if key in raw:
                    self.data[key] = raw[key]
            self._sanitize()
        except Exception as exc:  # noqa: BLE001
            self.load_error = str(exc)
            self.data = copy.deepcopy(DEFAULT_CONFIG)
        return self.data

    def _sanitize(self):
        self.data["host"] = str(self.data.get("host") or "").strip()
        try:
            port = int(self.data.get("port", DEFAULT_PORT))
            self.data["port"] = port if 1 <= port <= 65535 else DEFAULT_PORT
        except (TypeError, ValueError):
            self.data["port"] = DEFAULT_PORT

        tr = str(self.data.get("transport", "udp")).lower()
        self.data["transport"] = tr if tr in ("udp", "tcp") else "udp"

        conn = str(self.data.get("connection", "wifi")).lower()
        self.data["connection"] = conn if conn in ("wifi", "usb") else "wifi"

        try:
            self.data["sample_rate"] = resolve_sample_rate(int(self.data.get("sample_rate", 48000)))
        except (TypeError, ValueError):
            self.data["sample_rate"] = 48000

        try:
            self.data["format"] = normalize_format_name(str(self.data.get("format", "pcm16")))
        except ValueError:
            self.data["format"] = "pcm16"

        try:
            ch = int(self.data.get("channels", 1))
            self.data["channels"] = 2 if ch == 2 else 1
        except (TypeError, ValueError):
            self.data["channels"] = 1

        try:
            g = float(self.data.get("gain_db", 0.0))
            self.data["gain_db"] = max(-12.0, min(12.0, g))
        except (TypeError, ValueError):
            self.data["gain_db"] = 0.0

        self.data["backend"] = str(self.data.get("backend") or "auto").strip().lower()
        self.data["input_device"] = str(self.data.get("input_device") or "").strip()
        self.data["auto_reconnect"] = bool(self.data.get("auto_reconnect", True))
        self.data["wakelock"] = bool(self.data.get("wakelock", True))
        self.data["show_info"] = bool(self.data.get("show_info", True))

        ms = str(self.data.get("meter_style", "spectrum")).lower()
        self.data["meter_style"] = ms if ms in ("spectrum", "wave", "bar") else "spectrum"
        self.data["color"] = bool(self.data.get("color", True))

    def save(self):
        self._sanitize()
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = f"{self.path}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=2, sort_keys=True)
        os.replace(tmp, self.path)
