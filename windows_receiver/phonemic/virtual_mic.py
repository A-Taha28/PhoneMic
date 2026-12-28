"""Cross-platform virtual microphone helpers.

On Linux (Arch Linux / PipeWire / PulseAudio), manages a dedicated virtual sink (`PhoneMic_Sink`)
and virtual microphone source (`PhoneMic_Virtual_Mic`) using standard `pactl` modules so Discord,
OBS Studio, Firefox, and Chromium see a real input device while cues keep playing on real speakers.
On Windows, reports VB-CABLE detection consistently through the same VirtualMicStatus facade.
"""
import os
import re
import sys
import time
import shutil
import threading
import subprocess
from dataclasses import dataclass

from .const import CABLE_HINT

IS_WIN = sys.platform.startswith("win")
IS_LINUX = sys.platform.startswith("linux")

SINK_NAME = "PhoneMic_Sink"
SINK_DESC = "PhoneMic_Sink"
SOURCE_NAME = "PhoneMic_Virtual_Mic"
SOURCE_DESC = "PhoneMic_Virtual_Mic"
FRIENDLY_DEVICE_LABEL = "PhoneMic Virtual Mic (PipeWire/Pulse)"

import tempfile
_LOCK = threading.Lock()
_SESSION_MODULES = []
_PW_LOOPBACK_PROC = None
_RNNOISE_PROC = None
_RNNOISE_CONF_PATH = ""

RNNOISE_CANDIDATE_PATHS = (
    "/usr/lib/ladspa/librnnoise_ladspa.so",
    "/usr/lib64/ladspa/librnnoise_ladspa.so",
    "/usr/local/lib/ladspa/librnnoise_ladspa.so",
)
RNNOISE_SOURCE_NAME = "PhoneMic_RNNoise_Mic"


@dataclass(frozen=True)
class VirtualMicStatus:
    supported: bool
    backend: str
    active: bool
    sink_name: str = ""
    source_name: str = ""
    detail: str = ""


@dataclass(frozen=True)
class PulseSink:
    name: str
    description: str
    is_default: bool = False
    is_virtual: bool = False


def pactl_available():
    return IS_LINUX and bool(shutil.which("pactl"))


def pw_loopback_available():
    return IS_LINUX and bool(shutil.which("pw-loopback"))


def find_rnnoise_ladspa(exists_fn=os.path.exists):
    """Return path to `librnnoise_ladspa.so` if installed (Arch: `noise-suppression-for-voice`), else ''."""
    for p in RNNOISE_CANDIDATE_PATHS:
        if exists_fn(p):
            return p
    return ""


def build_pw_loopback_command(sink_name=SINK_NAME, source_name=SOURCE_NAME, channels=2,
                              sink_desc=SINK_DESC, source_desc=SOURCE_DESC):
    """Return argv list for native PipeWire `pw-loopback` creating a sink + virtual mic source."""
    ch_pos = "[FL FR]" if int(channels) >= 2 else "[MONO]"
    capture_props = (
        f"media.class=Audio/Sink "
        f"node.name={sink_name} "
        f"node.description={sink_desc} "
        f"audio.position={ch_pos}"
    )
    playback_props = (
        f"media.class=Audio/Source "
        f"node.name={source_name} "
        f"node.description={source_desc} "
        f"audio.position={ch_pos}"
    )
    return [
        "pw-loopback",
        "--name=phonemic-virtual-mic",
        f"--capture-props={capture_props}",
        f"--playback-props={playback_props}",
    ]


def build_pactl_null_sink_args(sink_name=SINK_NAME, sink_desc=SINK_DESC, channels=2):
    """Return `pactl load-module` arguments for a null sink with explicit channel map."""
    ch = 2 if int(channels) >= 2 else 1
    cmap = "front-left,front-right" if ch == 2 else "mono"
    return [
        "load-module",
        "module-null-sink",
        f"sink_name={sink_name}",
        f"channels={ch}",
        f"channel_map={cmap}",
        f"sink_properties=device.description={sink_desc}",
    ]


def build_pactl_remap_source_args(sink_name=SINK_NAME, source_name=SOURCE_NAME, source_desc=SOURCE_DESC, channels=2):
    """Return `pactl load-module` arguments for a remapped source without channel remix attenuation."""
    ch = 2 if int(channels) >= 2 else 1
    cmap = "front-left,front-right" if ch == 2 else "mono"
    return [
        "load-module",
        "module-remap-source",
        f"master={sink_name}.monitor",
        f"source_name={source_name}",
        f"channels={ch}",
        f"master_channel_map={cmap}",
        f"channel_map={cmap}",
        "remix=no",
        f"source_properties=device.description={source_desc}",
    ]


def _ensure_unity_volume(sink_name=SINK_NAME, source_name=SOURCE_NAME):
    """Set newly created virtual sink/source to unity 100% (0 dB) and unmuted.

    WirePlumber defaults new routes to 0.064 cubic (40%), which makes the virtual mic far
    quieter than Windows VB-CABLE (100% / 0 dB). Never boosts above 100%.
    """
    if not pactl_available():
        return
    for cmd in (
        ("set-sink-mute", sink_name, "0"),
        ("set-sink-volume", sink_name, "100%"),
        ("set-source-mute", source_name, "0"),
        ("set-source-volume", source_name, "100%"),
    ):
        _run_pactl(*cmd)


def build_rnnoise_filter_chain_conf(plugin_path, target_source=SOURCE_NAME, output_name=RNNOISE_SOURCE_NAME,
                                    vad_threshold=50.0):
    """Generate a PipeWire `libpipewire-module-filter-chain` config snippet for RNNoise."""
    vad = max(0.0, min(99.0, float(vad_threshold)))
    safe_plugin = str(plugin_path).replace("\\", "\\\\").replace('"', '\\"')
    return (
        "context.modules = [\n"
        "  { name = libpipewire-module-filter-chain\n"
        "    args = {\n"
        "      node.description = \"PhoneMic RNNoise Mic\"\n"
        "      media.name       = \"PhoneMic RNNoise Mic\"\n"
        "      filter.graph = {\n"
        "        nodes = [\n"
        "          {\n"
        "            type    = ladspa\n"
        "            name    = rnnoise\n"
        f"            plugin  = \"{safe_plugin}\"\n"
        "            label   = noise_suppressor_stereo\n"
        f"            control = {{ \"VAD Threshold (%)\" = {vad:.1f} }}\n"
        "          }\n"
        "        ]\n"
        "      }\n"
        "      capture.props = {\n"
        "        node.name    = \"effect_input.phonemic_rnnoise\"\n"
        "        node.passive = true\n"
        f"        target.object = \"{target_source}\"\n"
        "        audio.rate   = 48000\n"
        "      }\n"
        "      playback.props = {\n"
        f"        node.name    = \"{output_name}\"\n"
        "        media.class  = Audio/Source\n"
        "        audio.rate   = 48000\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "]\n"
    )


def rnnoise_status():
    """Return `(available: bool, plugin_path: str, active: bool, detail: str)`."""
    if not IS_LINUX:
        return False, "", False, "RNNoise PipeWire filter is Linux-only."
    path = find_rnnoise_ladspa()
    with _LOCK:
        active = _RNNOISE_PROC is not None and _RNNOISE_PROC.poll() is None
    if not path:
        return False, "", False, "Install Arch package `noise-suppression-for-voice` to enable PipeWire RNNoise."
    if active:
        return True, path, True, f"Active ({RNNOISE_SOURCE_NAME})"
    return True, path, False, f"Available ({path})"


def mixer_command():
    """Return the first installed Linux graphical audio mixer/patchbay tool or empty list."""
    if not IS_LINUX:
        return []
    for cmd in ("pavucontrol", "pavucontrol-qt"):
        path = shutil.which(cmd)
        if path:
            return [path]
    return []


def patchbay_command():
    """Return a graphical PipeWire/JACK patchbay if installed."""
    if not IS_LINUX:
        return []
    for cmd in ("qpwgraph", "helvum", "carla", "catia"):
        path = shutil.which(cmd)
        if path:
            return [path]
    return []


def _clean_env():
    env = os.environ.copy()
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    return env


def _run_pactl(*args, timeout=3.0):
    exe = shutil.which("pactl")
    if not exe:
        return None
    try:
        return subprocess.run(
            [exe, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_clean_env(),
            timeout=timeout,
        )
    except Exception:
        return None


# ==============================================================================
# PURE PARSERS (unit-tested offline without requiring a running audio daemon)
# ==============================================================================
def parse_pactl_info(text):
    """Identify audio server backend and default sink from `pactl info` output."""
    backend = ""
    default_sink = ""
    for line in (text or "").splitlines():
        low = line.lower()
        if low.startswith("server name:"):
            val = line.split(":", 1)[1].strip()
            if "pipewire" in val.lower():
                backend = "PipeWire"
            elif "pulseaudio" in val.lower():
                backend = "PulseAudio"
            elif val:
                backend = val
        elif low.startswith("default sink:"):
            default_sink = line.split(":", 1)[1].strip()
    return backend, default_sink


def parse_pactl_sinks(text, default_sink=""):
    """Parse `LC_ALL=C pactl list sinks` into PulseSink objects."""
    sinks = []
    cur_name = ""
    cur_desc = ""
    cur_driver = ""

    def flush():
        if not cur_name:
            return
        desc = cur_desc or cur_name
        low_n = cur_name.lower()
        low_d = desc.lower()
        is_virt = (
            cur_name == SINK_NAME
            or "phonemic" in low_n
            or "module-null-sink" in cur_driver.lower()
            or "null" in cur_driver.lower()
            or "virtual" in low_d
        )
        sinks.append(
            PulseSink(
                name=cur_name,
                description=desc,
                is_default=(bool(default_sink) and cur_name == default_sink),
                is_virtual=is_virt,
            )
        )

    for raw in (text or "").splitlines():
        s = raw.strip()
        if s.startswith("Sink #"):
            flush()
            cur_name, cur_desc, cur_driver = "", "", ""
            continue
        if s.startswith("Name:"):
            cur_name = s.split(":", 1)[1].strip()
        elif s.startswith("Description:"):
            cur_desc = s.split(":", 1)[1].strip()
        elif s.startswith("Driver:"):
            cur_driver = s.split(":", 1)[1].strip()
    flush()
    return sinks


def parse_pactl_sources_short(text):
    """Extract source names from `pactl list sources short`."""
    names = set()
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) >= 2:
            names.add(parts[1].strip())
    return names


def parse_pactl_modules_short(text):
    """Parse `pactl list modules short` into `(module_id, module_name, args)` tuples."""
    out = []
    for line in (text or "").splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            parts = line.split(None, 2)
        if len(parts) >= 2:
            mid = parts[0].strip()
            mname = parts[1].strip()
            margs = parts[2].strip() if len(parts) >= 3 else ""
            if mid.isdigit():
                out.append((mid, mname, margs))
    return out


# ==============================================================================
# LIVE QUERIES & LIFECYCLE
# ==============================================================================
def server_info():
    """Return `(backend, default_sink)` or `("", "")` when daemon is unreachable."""
    if not pactl_available():
        return "", ""
    p = _run_pactl("info")
    if not p or p.returncode != 0:
        return "", ""
    backend, default_sink = parse_pactl_info(p.stdout)
    p_def = _run_pactl("get-default-sink")
    if p_def and p_def.returncode == 0 and p_def.stdout.strip():
        default_sink = p_def.stdout.strip().splitlines()[0].strip()
    return backend or "PulseAudio", default_sink


def list_sinks():
    if not pactl_available():
        return []
    backend, default_sink = server_info()
    if not backend:
        return []
    p = _run_pactl("list", "sinks")
    if not p or p.returncode != 0:
        return []
    return parse_pactl_sinks(p.stdout, default_sink=default_sink)


def list_sources_short():
    if not pactl_available():
        return set()
    p = _run_pactl("list", "sources", "short")
    if not p or p.returncode != 0:
        return set()
    return parse_pactl_sources_short(p.stdout)


def status(devs=None):
    """Inspect current virtual microphone readiness for either Windows or Linux."""
    if IS_WIN:
        has_cable = bool(devs and any(getattr(d, "is_cable", False) for d in devs))
        return VirtualMicStatus(
            supported=True,
            backend="VB-CABLE",
            active=has_cable,
            sink_name=CABLE_HINT if has_cable else "",
            source_name="CABLE Output (VB-Audio Virtual Cable)" if has_cable else "",
            detail=(
                "VB-CABLE active. Select CABLE Output in Discord, OBS, or Zoom."
                if has_cable
                else f"No VB-CABLE found. Install free VB-CABLE and pick \"{CABLE_HINT}\"."
            ),
        )
    if not IS_LINUX:
        return VirtualMicStatus(
            supported=False,
            backend="Unavailable",
            active=False,
            detail="Automatic virtual mic management requires Linux PipeWire/PulseAudio or Windows VB-CABLE.",
        )
    if not pactl_available():
        return VirtualMicStatus(
            supported=False,
            backend="Unavailable",
            active=False,
            detail="`pactl` not found. Install pipewire-pulse (or pulseaudio) to create virtual microphones.",
        )
    backend, _ = server_info()
    if not backend:
        return VirtualMicStatus(
            supported=False,
            backend="Unavailable",
            active=False,
            detail="PipeWire / PulseAudio user daemon is not responding.",
        )
    sinks = {s.name: s for s in list_sinks()}
    sources = list_sources_short()
    sink_ok = SINK_NAME in sinks
    source_ok = SOURCE_NAME in sources
    if sink_ok and source_ok:
        return VirtualMicStatus(
            supported=True,
            backend=backend,
            active=True,
            sink_name=SINK_NAME,
            source_name=SOURCE_NAME,
            detail=f"{backend} virtual mic active. Choose \"{SOURCE_NAME}\" as microphone in Discord, OBS, or browsers.",
        )
    if sink_ok and not source_ok:
        return VirtualMicStatus(
            supported=True,
            backend=backend,
            active=False,
            sink_name=SINK_NAME,
            source_name="",
            detail=f"{backend} sink exists without remap source. Click Create Virtual Mic to repair.",
        )
    return VirtualMicStatus(
        supported=True,
        backend=backend,
        active=False,
        detail=f"{backend} ready. Click Create Virtual Mic (or enable auto-create) to route to Discord/OBS.",
    )


def has_session_modules():
    with _LOCK:
        pw_alive = _PW_LOOPBACK_PROC is not None and _PW_LOOPBACK_PROC.poll() is None
        rn_alive = _RNNOISE_PROC is not None and _RNNOISE_PROC.poll() is None
        return bool(_SESSION_MODULES) or pw_alive or rn_alive


def _stop_proc(proc):
    if proc is None:
        return False
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=1.0)
        return True
    except Exception:
        return False


def start_rnnoise_filter(target_source=SOURCE_NAME, vad_threshold=50.0):
    """Start optional PipeWire RNNoise filter chain if `librnnoise_ladspa.so` and `pipewire` exist."""
    global _RNNOISE_PROC, _RNNOISE_CONF_PATH
    if not IS_LINUX:
        return False, "RNNoise PipeWire filter is Linux-only."
    plugin = find_rnnoise_ladspa()
    if not plugin:
        return False, "RNNoise LADSPA plugin not found (Arch: sudo pacman -S noise-suppression-for-voice)."
    pw_bin = shutil.which("pipewire")
    if not pw_bin:
        return False, "`pipewire` binary not found."
    with _LOCK:
        if _RNNOISE_PROC is not None and _RNNOISE_PROC.poll() is None:
            return True, f"RNNoise filter already active ({RNNOISE_SOURCE_NAME})."
    try:
        fd, conf_path = tempfile.mkstemp(prefix="phonemic-rnnoise-", suffix=".conf")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(build_rnnoise_filter_chain_conf(plugin, target_source=target_source, vad_threshold=vad_threshold))
        proc = subprocess.Popen(
            [pw_bin, "-c", conf_path],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=_clean_env(),
        )
        time.sleep(0.2)
        if proc.poll() is not None:
            try:
                os.unlink(conf_path)
            except OSError:
                pass
            return False, "PipeWire RNNoise filter-chain exited immediately."
        with _LOCK:
            _RNNOISE_PROC = proc
            _RNNOISE_CONF_PATH = conf_path
        return True, f"RNNoise virtual mic '{RNNOISE_SOURCE_NAME}' started."
    except Exception as exc:
        return False, f"Could not start RNNoise filter-chain: {exc}"


def stop_rnnoise_filter():
    global _RNNOISE_PROC, _RNNOISE_CONF_PATH
    with _LOCK:
        proc, _RNNOISE_PROC = _RNNOISE_PROC, None
        conf, _RNNOISE_CONF_PATH = _RNNOISE_CONF_PATH, ""
    stopped = _stop_proc(proc)
    if conf and os.path.exists(conf):
        try:
            os.unlink(conf)
        except OSError:
            pass
    return stopped


def _create_via_pw_loopback(channels=2):
    global _PW_LOOPBACK_PROC
    exe = shutil.which("pw-loopback")
    if not exe:
        return False, "pw-loopback is not available.", False
    with _LOCK:
        if _PW_LOOPBACK_PROC is not None and _PW_LOOPBACK_PROC.poll() is None:
            return True, f"PipeWire loopback virtual mic '{SOURCE_NAME}' is already running.", False
    cmd = build_pw_loopback_command(channels=channels)
    cmd[0] = exe
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=_clean_env(),
        )
    except Exception as exc:
        return False, f"Could not start pw-loopback: {exc}", False
    # Brief readiness wait so PipeWire registers sink/source nodes
    ready = False
    for _ in range(10):
        if proc.poll() is not None:
            return False, "pw-loopback exited immediately.", False
        if pactl_available():
            if SOURCE_NAME in list_sources_short():
                ready = True
                break
        time.sleep(0.05)
    with _LOCK:
        _PW_LOOPBACK_PROC = proc
    if ready:
        _ensure_unity_volume(SINK_NAME, SOURCE_NAME)
    suffix = "" if ready else " (registering)"
    return True, f"Created PipeWire pw-loopback virtual mic '{SOURCE_NAME}'{suffix}.", True


def create_virtual_mic(backend_pref="auto", channels=2, enable_rnnoise=False):
    """Ensure `PhoneMic_Sink` and `PhoneMic_Virtual_Mic` exist on Linux.

    `backend_pref`: `'auto'` (prefer native `pw-loopback` on PipeWire, fallback to `pactl`),
    `'pipewire'`, or `'pactl'`.
    Returns `(ok: bool, message: str, created_new: bool)`.
    """
    if not IS_LINUX:
        return False, "Virtual microphone creation is Linux-only.", False

    backend, _ = server_info()
    pref = (backend_pref or "auto").strip().lower()
    if pref == "pipewire" or (pref == "auto" and backend == "PipeWire" and pw_loopback_available()):
        # Check if an external/existing node already provides PhoneMic_Virtual_Mic
        if pactl_available():
            sinks = {s.name for s in list_sinks()}
            sources = list_sources_short()
            if SINK_NAME in sinks and SOURCE_NAME in sources:
                if enable_rnnoise:
                    start_rnnoise_filter()
                return True, f"Virtual microphone '{SOURCE_NAME}' is already active (PipeWire).", False
        ok, msg, created = _create_via_pw_loopback(channels=channels)
        if ok:
            if enable_rnnoise:
                rn_ok, rn_msg = start_rnnoise_filter()
                if not rn_ok:
                    msg = f"{msg} ({rn_msg})"
            return True, msg, created
        if pref == "pipewire":
            return False, msg, False
        # Auto mode falls through cleanly to pactl if pw-loopback failed.

    if not pactl_available():
        return False, "Neither pw-loopback nor pactl found. Install pipewire and pipewire-pulse on Arch Linux.", False
    if not backend:
        return False, "PipeWire / PulseAudio daemon is not running in this user session.", False

    sinks = {s.name for s in list_sinks()}
    sources = list_sources_short()
    if SINK_NAME in sinks and SOURCE_NAME in sources:
        if enable_rnnoise:
            start_rnnoise_filter()
        return True, f"Virtual microphone '{SOURCE_NAME}' is already active ({backend}).", False

    created_new = False
    new_ids = []
    if SINK_NAME not in sinks:
        p = _run_pactl(*build_pactl_null_sink_args(SINK_NAME, SINK_DESC, channels=channels))
        if not p or p.returncode != 0:
            err = (p.stderr or p.stdout or "pactl failed").strip() if p else "failed to run pactl"
            return False, f"Could not create {SINK_NAME}: {err}", False
        mid = p.stdout.strip()
        if re.fullmatch(r"\d+", mid):
            new_ids.append(mid)
        created_new = True
        # Give PipeWire/PulseAudio a brief beat to register `<sink>.monitor`
        for _ in range(8):
            if f"{SINK_NAME}.monitor" in list_sources_short():
                break
            time.sleep(0.05)

    sources = list_sources_short()
    if SOURCE_NAME not in sources:
        p2 = _run_pactl(*build_pactl_remap_source_args(SINK_NAME, SOURCE_NAME, SOURCE_DESC, channels=channels))
        if not p2 or p2.returncode != 0:
            err = (p2.stderr or p2.stdout or "pactl failed").strip() if p2 else "failed to run pactl"
            # Roll back partially created sink if we just loaded it
            for mid in reversed(new_ids):
                _run_pactl("unload-module", mid)
            return False, f"Could not create {SOURCE_NAME}: {err}", False
        mid2 = p2.stdout.strip()
        if re.fullmatch(r"\d+", mid2):
            new_ids.append(mid2)
        created_new = True

    if new_ids:
        with _LOCK:
            for mid in new_ids:
                if mid not in _SESSION_MODULES:
                    _SESSION_MODULES.append(mid)

    if created_new:
        _ensure_unity_volume(SINK_NAME, SOURCE_NAME)

    msg = f"Created {backend} virtual mic '{SOURCE_NAME}' -> sink '{SINK_NAME}'."
    if enable_rnnoise:
        rn_ok, rn_msg = start_rnnoise_filter()
        if not rn_ok:
            msg = f"{msg} ({rn_msg})"
    return True, msg, created_new


def ensure_virtual_mic_alive(backend_pref="auto", channels=2, enable_rnnoise=False):
    """Recreate the virtual mic if PipeWire/PulseAudio restarted and dropped our nodes."""
    if not IS_LINUX:
        return False, "Not on Linux", False
    st = status()
    if st.active:
        if enable_rnnoise:
            _, _, rn_active, _ = rnnoise_status()
            if not rn_active:
                start_rnnoise_filter()
        return True, st.detail, False
    return create_virtual_mic(backend_pref=backend_pref, channels=channels, enable_rnnoise=enable_rnnoise)


def remove_virtual_mic(session_only=False):
    """Unload PhoneMic virtual microphone modules and stop pw-loopback/RNNoise helpers."""
    global _PW_LOOPBACK_PROC
    if not IS_LINUX:
        return False, "Virtual microphone removal is Linux-only."

    stopped_rn = stop_rnnoise_filter()
    with _LOCK:
        pw_proc, _PW_LOOPBACK_PROC = _PW_LOOPBACK_PROC, None
    stopped_pw = _stop_proc(pw_proc)

    if session_only:
        with _LOCK:
            ids = list(reversed(_SESSION_MODULES))
            _SESSION_MODULES.clear()
        unloaded = 0
        if pactl_available():
            for mid in ids:
                p = _run_pactl("unload-module", mid)
                if p and p.returncode == 0:
                    unloaded += 1
        parts = []
        if stopped_pw:
            parts.append("stopped pw-loopback")
        if stopped_rn:
            parts.append("stopped RNNoise filter")
        if unloaded:
            parts.append(f"unloaded {unloaded} module(s)")
        return True, (", ".join(parts).capitalize() + ".") if parts else "No session virtual microphone modules to clean up."

    if not pactl_available():
        if stopped_pw or stopped_rn:
            return True, "Stopped session PipeWire virtual microphone helper(s)."
        return False, "pactl is not available."

    p = _run_pactl("list", "modules", "short")
    if not p or p.returncode != 0:
        if stopped_pw or stopped_rn:
            return True, "Stopped PipeWire virtual microphone helper(s)."
        return False, "Could not query PipeWire/PulseAudio modules."
    mods = parse_pactl_modules_short(p.stdout)

    # Unload dependent remap-source modules first, then null-sink modules
    targets_source = []
    targets_sink = []
    for mid, mname, margs in mods:
        if SOURCE_NAME in margs or (mname == "module-remap-source" and SINK_NAME in margs):
            targets_source.append(mid)
        elif SINK_NAME in margs:
            targets_sink.append(mid)

    with _LOCK:
        for mid in reversed(_SESSION_MODULES):
            if mid not in targets_source and mid not in targets_sink:
                targets_sink.append(mid)
        _SESSION_MODULES.clear()

    if not targets_source and not targets_sink:
        if stopped_pw or stopped_rn:
            return True, "Stopped PipeWire virtual microphone helper(s)."
        return True, "No PhoneMic virtual microphone modules were loaded."

    errors = []
    removed = 0
    for mid in targets_source + targets_sink:
        r = _run_pactl("unload-module", mid)
        if r and r.returncode == 0:
            removed += 1
        else:
            errors.append(mid)
    if errors and removed == 0 and not stopped_pw:
        return False, f"Failed to unload module(s): {', '.join(errors)}"
    return True, f"Removed virtual microphone ({removed} module(s) unloaded)."

