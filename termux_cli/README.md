# PhoneMic Termux CLI (`phonemic`)

Lightweight, zero-`pip` Python CLI client for **Termux on Android** that streams your phone's microphone to any **PhoneMic PC Receiver** (Windows, Linux, or CLI Receiver) over Wi-Fi or USB, with a color-coded studio dashboard, built-in settings menu, microphone permission assistant, and full diagnostics.

## Quick Setup in Termux

```bash
cd PhoneMic/termux_cli
bash setup_termux.sh
```

`setup_termux.sh` explains what each dependency does (`python`, `pulseaudio`, `sox`, `termux-api`) and asks which ones you want to install, then installs the `phonemic` command into `$PREFIX/bin`.

Or run directly without installing anything extra first (on first launch, `phonemic` will show what dependencies do and ask if you want to install missing ones):

```bash
python3 phonemic --scan
```

---

## Microphone Permission Assistant (`phonemic permission`)

Android Termux installations differ in how microphone access works:

- **With Termux:API** (`Termux:API` Android app + `pkg install termux-api`):
  Run `phonemic permission` and select option `[1]` to trigger Android's runtime `RECORD_AUDIO` prompt via `termux-microphone-record`, or `[2]` to open App Settings for `com.termux.api`.
- **Without Termux:API**:
  Run `phonemic permission` and choose `[3]` to open Android App Settings (`Apps -> Termux -> Permissions -> Microphone`), or `[4]` on rooted devices to grant `RECORD_AUDIO` via `su pm grant` / `appops set`.
  If your Termux APK build omits `RECORD_AUDIO` from its manifest (so no Microphone toggle appears in Android Settings), `phonemic permission` detects that automatically and guides you on pairing with Termux:API or a Termux build with mic permissions.

---

## Usage

### 1. Auto-Discover PC Receiver & Stream (Wi-Fi)

```bash
phonemic --scan
```

### 2. Connect Directly by IP, `host:port`, or Pairing URI

```bash
phonemic --host 192.168.1.42
phonemic 192.168.1.42:5001 --transport tcp
phonemic --uri "phonemic://192.168.1.42:5001?t=UDP"
```

### 3. Easy Configuration (`phonemic config` / `phonemic settings`)

Open the numbered interactive settings editor:

```bash
phonemic config
```

Or read/change settings directly from the shell:

```bash
phonemic config show
phonemic config set host 192.168.1.42
phonemic config set rate 48000
phonemic config set format pcm24
phonemic config set channels 2
phonemic config set gain +3.0
phonemic config get host
phonemic config reset
```

### 4. Diagnostics (`phonemic diagnostic`)

Run a comprehensive self-test of Python environment, audio backends, live 0.3s microphone capture probe, Termux wake-lock, local network interfaces, UDP/TCP socket stack, receiver discovery, target reachability, and `PM01`/`PM04` DSP framing:

```bash
phonemic diagnostic
phonemic diagnostic --json
phonemic diagnostic --no-scan --no-mic
```

### 5. USB Modes (USB Tethering or `adb reverse`)

- **USB Tethering**: Enable USB Tethering on Android, then run:
  ```bash
  phonemic --usb --scan
  ```
- **ADB Reverse Tunnel** (from your PC run `adb reverse tcp:5001 tcp:5001`):
  ```bash
  phonemic --host 127.0.0.1 --transport tcp
  ```

### 6. Audio Quality, Formats, Gain & Headless Mode

```bash
# Studio 48 kHz 24-bit Stereo over UDP (uses PM04 extended header)
phonemic --scan --rate 48000 --format pcm24 --channels 2 --gain-db 3.0

# Quality shortcuts: studio (48k), balanced (24k), economy (16k)
phonemic --scan --quality balanced

# Headless / tmux / JSON telemetry stream
phonemic --host 192.168.1.42 --headless
phonemic --host 192.168.1.42 --json
```

### Command Reference

| Command | Purpose |
| --- | --- |
| `phonemic [send]` | Stream microphone with live color-coded studio dashboard |
| `phonemic config` | Open interactive settings menu (`show`/`get`/`set`/`reset` also supported) |
| `phonemic diagnostic` | Full environment, capture, mic probe, network, discovery & DSP diagnostics |
| `phonemic permission` | Interactive mic permission assistant (Termux:API & non-Termux:API) |
| `phonemic setup` | Show dependency roles and install missing audio packages |
| `phonemic discover` | Find PhoneMic PC receivers on Wi-Fi or USB (`--usb`) |
| `phonemic devices` | List detected capture backends, PulseAudio sources, and local IPs |
| `phonemic check` | Quick capture backend inspection and setup advice |
| `phonemic info` | Show hardware, network, protocol, and saved config details |

---

## Live Studio Dashboard & Shortcuts

The TUI uses color-coded bordered cards that switch between a 2-column landscape layout (`>= 84` columns) and a stacked full-width portrait layout (`< 84` columns), showing segmented Green/Yellow/Red VU metering with a 2.2s peak-hold marker, RMS & clip headroom indicators, packet/bitrate telemetry, hardware info, and rolling events.

| Key | Action |
| --- | --- |
| `M` / `P` | Toggle mute (synced bidirectionally with PC receiver) |
| `+` / `-` | Step software gain (`+1 dB` / `-1 dB`, range `-12` to `+12 dB`) |
| `0` | Reset gain to `0.0 dB` |
| `I` / `H` | Show / hide device, network & rolling event panel |
| `V` | Cycle meter style (`spectrum` -> `wave` -> `bar`) |
| `F` | Re-scan network for PC receiver live |
| `S` | Open interactive Configuration / Settings menu live |
| `G` | Open Microphone Permission Assistant |
| `C` | Clear packet, clip & uptime statistics |
| `Q` | Clean exit (releases wake-lock) |

---

## Audio Capture Backend Priority

When `--backend auto` (default) is active, `phonemic` ranks capture backends in latency order:

1. **PulseAudio (`parec`)** — lowest latency via Termux OpenSL ES (`module-sles-source`)
2. **SoX (`rec` / `sox`)** — lightweight raw pipe fallback
3. **FFmpeg (`ffmpeg`)** — PulseAudio/ALSA raw PCM pipe fallback
4. **PortAudio (`sounddevice`)** — Python PortAudio fallback when available
