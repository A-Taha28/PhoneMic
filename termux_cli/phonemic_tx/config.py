"""XDG JSON configuration persistence and typed setting helpers for PhoneMic Termux CLI."""

from __future__ import annotations

import copy
import json
import os

from . import DEFAULT_PORT
from .protocol import normalize_format_name, normalize_stream_key_hex, resolve_sample_rate

DEFAULT_CONFIG = {
    "first_run_done": False,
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
    "nickname": "",
    "stream_key": "",
}

KEY_ALIASES = {
    "rate": "sample_rate",
    "sr": "sample_rate",
    "sample-rate": "sample_rate",
    "fmt": "format",
    "ch": "channels",
    "gain": "gain_db",
    "gain-db": "gain_db",
    "device": "input_device",
    "input-device": "input_device",
    "reconnect": "auto_reconnect",
    "auto-reconnect": "auto_reconnect",
    "info": "show_info",
    "show-info": "show_info",
    "meter": "meter_style",
    "meter-style": "meter_style",
    "first-run-done": "first_run_done",
    "nick": "nickname",
    "name": "nickname",
    "display-name": "nickname",
    "key": "stream_key",
    "stream-key": "stream_key",
}


def default_config_path() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "phonemic-termux", "config.json")


def _parse_bool(raw) -> bool:
    if isinstance(raw, bool):
        return raw
    txt = str(raw).strip().lower()
    if txt in ("1", "true", "yes", "y", "on", "enable", "enabled"):
        return True
    if txt in ("0", "false", "no", "n", "off", "disable", "disabled"):
        return False
    raise ValueError(f"Expected boolean value (true/false/on/off), got '{raw}'")


class ConfigStore:
    """Loads, validates, updates, and saves Termux CLI user settings safely."""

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
            for key, _default_val in DEFAULT_CONFIG.items():
                if key in raw:
                    self.data[key] = raw[key]
            # Existing configs written before first_run_done existed count as already initialized
            if "first_run_done" not in raw and any(k in raw for k in ("host", "sample_rate", "backend")):
                self.data["first_run_done"] = True
            self._sanitize()
        except Exception as exc:  # noqa: BLE001
            self.load_error = str(exc)
            self.data = copy.deepcopy(DEFAULT_CONFIG)
        return self.data

    def _sanitize(self):
        self.data["first_run_done"] = bool(self.data.get("first_run_done", False))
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
            self.data["gain_db"] = max(-12.0, min(12.0, round(g, 1)))
        except (TypeError, ValueError):
            self.data["gain_db"] = 0.0

        backend = str(self.data.get("backend") or "auto").strip().lower()
        self.data["backend"] = backend if backend in ("auto", "pulse", "sox", "ffmpeg", "termux-api", "sounddevice") else "auto"
        self.data["input_device"] = str(self.data.get("input_device") or "").strip()
        self.data["auto_reconnect"] = bool(self.data.get("auto_reconnect", True))
        self.data["wakelock"] = bool(self.data.get("wakelock", True))
        self.data["show_info"] = bool(self.data.get("show_info", True))

        ms = str(self.data.get("meter_style", "spectrum")).lower()
        self.data["meter_style"] = ms if ms in ("spectrum", "wave", "bar") else "spectrum"
        self.data["color"] = bool(self.data.get("color", True))
        self.data["nickname"] = str(self.data.get("nickname") or "").strip()[:28]
        self.data["stream_key"] = normalize_stream_key_hex(self.data.get("stream_key", ""))

    def resolve_key(self, key: str) -> str:
        norm = (key or "").strip().lower()
        canonical = KEY_ALIASES.get(norm, norm.replace("-", "_"))
        if canonical not in DEFAULT_CONFIG:
            valid = ", ".join(DEFAULT_CONFIG.keys())
            raise KeyError(f"Unknown setting '{key}'. Valid keys: {valid}")
        return canonical

    def get_value(self, key: str):
        return self.data[self.resolve_key(key)]

    def set_value(self, key: str, raw_value):
        k = self.resolve_key(key)
        if k == "host":
            val = str(raw_value or "").strip()
        elif k == "port":
            val = int(raw_value)
            if not (1 <= val <= 65535):
                raise ValueError("Port must be between 1 and 65535")
        elif k == "transport":
            val = str(raw_value).strip().lower()
            if val not in ("udp", "tcp"):
                raise ValueError("Transport must be 'udp' or 'tcp'")
        elif k == "connection":
            val = str(raw_value).strip().lower()
            if val not in ("wifi", "usb"):
                raise ValueError("Connection must be 'wifi' or 'usb'")
        elif k == "sample_rate":
            txt = str(raw_value).strip().lower()
            if txt in ("studio", "balanced", "economy", "48k", "24k", "16k"):
                val = resolve_sample_rate(quality=txt)
            else:
                val = resolve_sample_rate(rate=int(raw_value))
        elif k == "format":
            val = normalize_format_name(str(raw_value))
        elif k == "channels":
            txt = str(raw_value).strip().lower()
            if txt in ("mono", "1"):
                val = 1
            elif txt in ("stereo", "2"):
                val = 2
            else:
                raise ValueError("Channels must be 1 (mono) or 2 (stereo)")
        elif k == "gain_db":
            val = max(-12.0, min(12.0, round(float(raw_value), 1)))
        elif k == "backend":
            val = str(raw_value).strip().lower()
            if val not in ("auto", "pulse", "sox", "ffmpeg", "termux-api", "sounddevice"):
                raise ValueError("Backend must be one of: auto, pulse, sox, ffmpeg, termux-api, sounddevice")
        elif k == "input_device":
            val = str(raw_value or "").strip()
        elif k == "meter_style":
            val = str(raw_value).strip().lower()
            if val not in ("spectrum", "wave", "bar"):
                raise ValueError("Meter style must be one of: spectrum, wave, bar")
        elif k == "nickname":
            val = str(raw_value or "").strip()[:28]
        elif k == "stream_key":
            raw_txt = str(raw_value or "").strip()
            if not raw_txt:
                val = ""
            else:
                val = normalize_stream_key_hex(raw_txt)
                if not val:
                    raise ValueError("Stream key must be empty or a 32-character hexadecimal string")
        else:
            val = _parse_bool(raw_value)

        self.data[k] = val
        self.save()
        return k, val

    def reset(self, keep_first_run: bool = True):
        done = self.data.get("first_run_done", True) if keep_first_run else False
        self.data = copy.deepcopy(DEFAULT_CONFIG)
        self.data["first_run_done"] = bool(done)
        self.save()

    def save(self):
        self._sanitize()
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = f"{self.path}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=2, sort_keys=True)
        os.replace(tmp, self.path)
