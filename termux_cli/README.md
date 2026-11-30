# PhoneMic Termux CLI

Lightweight, zero-`pip` Python CLI client for **Termux on Android** that streams your phone's microphone to any **PhoneMic PC Receiver** (Windows, Linux, or CLI Receiver) over Wi-Fi or USB, complete with live ANSI metering and telemetry.

## Quick Setup in Termux

```bash
cd PhoneMic/termux_cli
bash setup_termux.sh
```

Or install manually with just `pkg`:

```bash
pkg update && pkg install -y python pulseaudio
pulseaudio --start --load="module-sles-source" --exit-idle-time=-1
python phonemic_termux.py check
```

> Make sure Android Microphone permission is allowed for **Termux** (`Android Settings -> Apps -> Termux -> Permissions -> Microphone`).
> Optional: install the **Termux:API** app + `pkg install termux-api` for automatic CPU wake-lock (`termux-wake-lock`) and battery/audio hardware info.

---

## Usage

### 1. Auto-Discover PC Receiver & Stream (Wi-Fi)

```bash
phonemic-termux --scan
```

### 2. Connect Directly by IP, `host:port`, or Pairing URI

```bash
phonemic-termux --host 192.168.1.42
phonemic-termux 192.168.1.42:5001 --transport tcp
phonemic-termux --uri "phonemic://192.168.1.42:5001?t=UDP"
```

### 3. USB Modes (USB Tethering or `adb reverse`)

- **USB Tethering**: Enable USB Tethering on Android, then run:
  ```bash
  phonemic-termux --usb --scan
  ```
- **ADB Reverse Tunnel** (from your PC run `adb reverse tcp:5001 tcp:5001`):
  ```bash
  phonemic-termux --host 127.0.0.1 --transport tcp
  ```

### 4. Audio Quality, Formats, Gain & Headless Mode

```bash
# Studio 48 kHz 24-bit Stereo over UDP (uses PM04 extended header)
phonemic-termux --scan --rate 48000 --format pcm24 --channels 2 --gain-db 3.0

# Quality shortcuts: studio (48k), balanced (24k), economy (16k)
phonemic-termux --scan --quality balanced

# Headless / tmux / JSON telemetry stream
phonemic-termux --host 192.168.1.42 --headless
phonemic-termux --host 192.168.1.42 --json
```

### 5. Diagnostic & Info Commands

| Command | Purpose |
| --- | --- |
| `phonemic-termux check` | Inspect Termux audio backends, wake-lock, and setup tips |
| `phonemic-termux discover` | Find PhoneMic PC receivers on Wi-Fi or USB (`--usb`) |
| `phonemic-termux devices` | List detected capture backends, PulseAudio sources, and local IPs |
| `phonemic-termux info` | Show full hardware, network, protocol, and saved config details |

---

## Interactive Controls (While Streaming)

| Key | Action |
| --- | --- |
| `M` / `P` | Toggle mute (synced bidirectionally with PC receiver) |
| `+` / `-` | Step software gain (`+1 dB` / `-1 dB`, range `-12` to `+12 dB`) |
| `0` | Reset gain to `0.0 dB` |
| `I` / `H` | Show / hide detailed device & network info panel |
| `V` | Cycle meter style (`spectrum` -> `wave` -> `bar`) |
| `F` | Re-scan network for PC receiver live |
| `C` | Clear packet & uptime statistics |
| `Q` | Clean exit (releases wake-lock) |

---

## Audio Capture Backend Priority

When `--backend auto` (default) is active, PhoneMic Termux CLI ranks capture backends in latency order:

1. **PulseAudio (`parec`)** — lowest latency via Termux OpenSL ES (`module-sles-source`)
2. **SoX (`rec` / `sox`)** — lightweight raw pipe fallback
3. **FFmpeg (`ffmpeg`)** — PulseAudio/ALSA raw PCM pipe fallback
4. **PortAudio (`sounddevice`)** — Python PortAudio fallback when available

If none are ready, the CLI prints exact `pkg install` and daemon startup commands tailored to your environment.
