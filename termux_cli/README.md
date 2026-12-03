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

## Microphone Permission & Termux:API Streaming (`phonemic permission`)

Android Termux installations differ in how microphone access works:

- **Why standard Termux has no Microphone toggle in Android Settings:**
  Official F-Droid / GitHub `com.termux` APKs omit `android.permission.RECORD_AUDIO` from their manifest. Android completely hides the Microphone permission for `com.termux`, so `pulseaudio` / `sox` inside Termux cannot access the mic directly (even with root `pm grant`).
- **Working Termux solution (`termux-api` live capture bridge):**
  1. Install **Termux** and **Termux:API** Android apps from the **exact same source** (both F-Droid or both GitHub — mixing Play Store Termux with F-Droid Termux:API breaks IPC).
  2. Install both CLI packages inside Termux:
     ```bash
     pkg install termux-api ffmpeg
     ```
  3. Open **Android Settings -> Apps -> Termux:API -> Permissions -> Microphone -> Allow** (Android 12+ blocks terminal popups; on Android 13+, tap `⋮` top-right -> **Allow restricted settings** first if Permissions are greyed out) and set **Battery** to **Unrestricted**.
  4. PhoneMic automatically streams live audio via the **`termux-api`** backend (`phonemic --backend termux-api` or `auto`) whenever `pulseaudio` has no mic source. Note that `termux-api` captures **16 kHz mono AMR-WB** via Android's `MediaRecorder` and upsamples via `ffmpeg` to your configured stream rate/channels.
- **Native fallback:** If you need raw 48 kHz PCM, dual-mic `Camcorder` / `Unprocessed` routing, or Android blocks Termux:API, use the native **PhoneMic Android app** (`PhoneMic.apk`), which has `RECORD_AUDIO` built in and connects to the same PC Receiver.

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
# Studio 48 kHz 24-bit Stereo over UDP
phonemic --scan --rate 48000 --format pcm24 --channels 2 --gain-db 3.0

# Quality shortcuts: studio (48k), balanced (24k), economy (16k)
phonemic --scan --quality balanced

# Headless / tmux / JSON telemetry stream
phonemic --host 192.168.1.42 --headless
phonemic --host 192.168.1.42 --json
```

### 7. Voice Chat & Walkie-Talkie Rooms (`phonemic voicechat` / `phonemic vc`)

Talk directly with **2 or more devices** on the same Wi-Fi network or hotspot—either as **Real-time Voice Chat** (open mic) or **Walkie-Talkie** (`Space`/`T` toggle talk):

```bash
# Guided setup (Mode -> Make/Join Room -> Nickname -> Room Name & Password):
phonemic voicechat
# or shorter alias:
phonemic vc
```

- **Make a room:** Enter a room name and optional password (or press Enter for an open room).
- **Join a room:** Enter the room name and password (press Enter if the room has no password).
- **Connected Devices panel:** Shows every member's nickname, device model, mode (`VC`/`PTT`), IP, status (`ACTIVE` / `TALK` / `LISTEN` / `MUTED`), and who is currently speaking.
- *(For Termux open-mic Voice Chat, headphones are recommended because Termux doesn't expose Android's hardware speakerphone echo canceler.)*

### 8. Updating from GitHub (`phonemic update`)

```bash
# Check GitHub Releases (or pull git checkout if cloned) and update in place:
phonemic update

# Only check whether a newer release is available:
phonemic update --check

# Update without confirmation prompt (preserves saved config.json):
phonemic update --yes
```

### Command Reference

| Command | Purpose |
| --- | --- |
| `phonemic [send]` | Stream microphone with live color-coded studio dashboard |
| `phonemic voicechat` (`vc`) | Multi-device LAN Voice Chat or Walkie-Talkie room (Make or Join) |
| `phonemic config` | Open interactive settings menu (`show`/`get`/`set`/`reset` also supported) |
| `phonemic diagnostic` | Full environment, capture, mic probe, network, discovery & DSP diagnostics |
| `phonemic permission` | Interactive mic permission assistant (Termux:API & non-Termux:API) |
| `phonemic setup` | Show dependency roles and install missing audio packages |
| `phonemic discover` | Find PhoneMic PC receivers on Wi-Fi or USB (`--usb`) |
| `phonemic devices` | List detected capture backends, PulseAudio sources, and local IPs |
| `phonemic check` | Quick capture backend inspection and setup advice |
| `phonemic info` | Show hardware, network, protocol, and saved config details |
| `phonemic update` | Check `github.com/Taha4727/PhoneMic` and self-update while preserving config |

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

1. **PulseAudio (`parec`)** — lowest latency via Termux OpenSL ES (`module-sles-source`) when Termux APK has mic access
2. **SoX (`rec` / `sox`)** — lightweight raw pipe fallback
3. **FFmpeg (`ffmpeg`)** — PulseAudio/ALSA raw PCM pipe fallback
4. **Termux:API (`termux-api` + `ffmpeg`)** — streams 16 kHz mono AMR-WB via the Termux:API companion app (upsampled by FFmpeg to stream rate) when `com.termux` omits `RECORD_AUDIO`
5. **PortAudio (`sounddevice`)** — Python PortAudio fallback when available
