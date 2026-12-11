> [!NOTE]
> **100% Written by AI**
> Every part of **PhoneMic** — the native Android app (Kotlin / Jetpack Compose), the Termux CLI transmitter (`phonemic`), the desktop GUI & CLI receivers (Python / CustomTkinter / NumPy), the real-time DSP pipeline, installers, packaging scripts, tests, and GitHub Actions workflows — was authored entirely by Artificial Intelligence.

> [!IMPORTANT]
> **Tested Receiver Platforms**
> The PC receiver has **only been tested on Windows 10/11 and Arch Linux** (with PipeWire / `pipewire-pulse`). Other Linux distributions and macOS include general support in code but are **untested**.

# PhoneMic (`v1.4.5`)

**PhoneMic** turns one or more Android phones into low-latency microphones for your computer over **Wi-Fi** or **USB Tethering**, using either the native **Android app** or the lightweight **Termux CLI (`phonemic`)**.

---

## Key Features

### 1. Android Application (`app/`)
* **Flexible Audio Formats (`PM01–PM03` & `PM04`)**:
  * **8–48 kHz** sample rates (including **Studio 48 kHz**, **Balanced 24 kHz**, **Economy 16 kHz**, plus 44.1 / 32 / 22.05 / 11.025 / 8 kHz).
  * **PCM 8-bit, 16-bit, 24-bit (Android 12+), and 32-bit Float** in Mono or Stereo.
* **Multiple Phone Mixing**: Connect 2 or more phones to the same receiver IP and port simultaneously.
* **Auto-Discovery & QR Pairing**:
  * Automatic LAN/USB receiver discovery (`PMD0` -> `PMA1`) or instant QR code camera scan.
* **Low-Latency Streaming & Mute Throttling**:
  * 10 ms `AudioRecord` frame capture with Push-to-Talk, live preamp gain, custom audio source routing (`Standard`, `Unprocessed`, `Voice Recognition`, `Voice Communication`, `Camcorder`), and `800 ms` silence keepalive throttling while muted/paused.
* **System Overlay, Quick Tile & Companion Sharing**:
  * Draggable mute overlay bubble, Quick Settings tile, OLED/custom Material 3 themes, 4 live visualizers, and built-in Share Sheet export for `phonemic_cli.py`.
* **LAN Voice Chat Rooms (Android, PC & Termux)**:
  * Create or join password-protected or public multi-device Voice Chat rooms over UDP (`5002`) with live per-device mute/volume/kick controls, Home-tab quick mic control, and platform icons.

### 2. Termux CLI Transmitter (`termux_cli/` — `phonemic`)
* **Zero `pip` Dependencies**: Pure Python standard-library CLI transmitter built specifically for Android Termux.
* **Color-Coded Studio TUI**: Responsive 2-column / portrait ANSI dashboard with VU/peak-hold bar, spectrum/waveform strip, packet & bitrate telemetry, and rolling events.
* **Multiple Capture Backends & Permission Troubleshooter**:
  * Ranked capture via **PulseAudio (`parec` / `OpenSL_ES_source`)**, **SoX**, **FFmpeg**, **`termux-api` live bridge** (`termux-microphone-record` + `ffmpeg`, capturing 16 kHz mono AMR-WB and upsampling to stream rate when `com.termux` omits `RECORD_AUDIO`), and **PortAudio (`sounddevice`)**.
  * Built-in `phonemic permission` wizard, `phonemic config` numbered settings menu, `phonemic diagnostic`, and first-run dependency selector.
* **Mute Throttling & Remote Sync**: Supports bidirectional PC mute sync (`PMP1`/`PMR1`), live gain (`+`/`-`), wake-lock guard, and `800 ms` silence keepalive throttling while muted.
* **Voice Chat & Walkie-Talkie (`phonemic voicechat` / `phonemic vc`)**: Multi-device LAN rooms with real-time Open-Mic or Walkie-Talkie PTT, optional room passwords, live connected-device roster, active-speaker indicator, and self-updating via `phonemic update`.

### 3. Desktop Receivers (`windows_receiver/`)
*(Tested on **Windows 10/11** and **Arch Linux** only)*

* **Full Studio GUI Receiver (`PhoneMicReceiver`)**:
  * Obsidian Studio UI with tray integration, global hotkeys (Windows), XDG desktop launcher (Linux), and per-device telemetry.
  * **Real-Time DSP Chain**: Input Gain -> Low/High-Cut Filter -> Noise Suppression -> Noise Gate -> Auto-Gain -> Voice Changer -> 5-Band Parametric EQ -> De-Esser -> Compressor -> Output.
  * **Multi-Device Mixing**: **Sum + Soft Limiter (`tanh`)** or **Auto-Duck Priority** (-12 dB ducking for secondary mics).
  * **Virtual Mic Routing**: **VB-Audio Virtual Cable (WASAPI)** on Windows, and automatic **`PhoneMic_Sink` / `PhoneMic Virtual Mic`** creation on Arch Linux PipeWire/PulseAudio.
  * **LAN Voice Chat Tab (`Voice Chat`)**: Host or join multi-device Voice Chat rooms directly from Windows or Linux with platform badges (Android, Linux, Windows, Termux), live speaker detection, and per-user volume/mute/kick controls.
* **Standalone CLI Receiver (`windows_receiver/phonemic_cli.py`)**:
  * Terminal receiver with dual-channel VU meters, headphone monitoring (`[M]`), Sum/Auto-Duck switching (`[X]`), mute sync (`[P]`), and gain (`+`/`-`/`0`).

---

## Connecting Your Phone to Your PC

1. Connect your phone and computer to the same Wi-Fi network (or enable **USB Tethering** in Android Settings / use `adb reverse tcp:5001 tcp:5001` with TCP).
2. Start **PhoneMic Receiver** (GUI or `phonemic_cli.py`) on your PC.
3. On your phone:
   * **Native Android App**: Tap **Auto-Detect Receiver** (or scan the receiver's QR code), then tap **Start Streaming**.
   * **Termux CLI**: Run `phonemic --scan` (or `phonemic --host <PC_IP>`).
4. To connect multiple phones at once, point all phones at the same receiver IP and port.

### Audio App Routing (Discord, OBS, Zoom, Browsers)
* **Windows 10/11**: Select **CABLE Input (VB-Audio Virtual Cable)** in PhoneMic Receiver, then choose **`CABLE Output (VB-Audio Virtual Cable)`** as your microphone in Discord/OBS/Zoom.
* **Arch Linux (PipeWire)**: Keep **Auto Virtual Mic** enabled in PhoneMic Receiver so it creates **`PhoneMic_Sink`** and **`PhoneMic Virtual Mic`**, then pick **`PhoneMic Virtual Mic`** in your apps.

---

## Releases & GitHub Actions (Manual Trigger)

Releases are triggered manually from the **Actions** tab via **"Manual Release (APK, Termux CLI, Windows & Linux)"**:

1. **`PhoneMic-debug.apk`** — Android application.
2. **`PhoneMic-Termux-CLI.tar.gz`** — Termux CLI (`phonemic`) package & setup script.
3. **`PhoneMicReceiver-Windows.zip`** — Windows `PhoneMicReceiver.exe`, `phonemic_cli.py`, and `fix_firewall.bat`.
4. **`PhoneMicReceiver-Linux.tar.gz`** — Linux `PhoneMicReceiver` binary, `phonemic_cli.py`, `setup_linux.sh`, `start_receiver.sh`, and `linux/PKGBUILD`.

---

## Architecture & Wire Protocol

```text
+---------------------------------------------------------------+
|                Android App  OR  Termux CLI                    |
|  AudioRecord / PulseAudio OpenSL ES / Termux:API -> 10ms PCM  |
|        |                                                      |
|  Framing: PM01–PM03 (Legacy) / PM04 (Extended Header)         |
+---------------------------------------------------------------+
                                |
                       UDP / TCP (Port 5001)
                                |
+---------------------------------------------------------------+
|                   PC Receiver Engine                          |
|  * UDP Beacon Discovery Responder (PMD0 -> PMA1)              |
|  * Multi-Client Demuxer & Per-Device Jitter Buffers           |
|  * Dynamic Resamplers (8–48 kHz -> 48 kHz)                    |
|  * Real-Time Mixer (Tanh Soft Limiter / Auto-Ducking)         |
|  * WASAPI (Windows 10/11) / PipeWire-Pulse (Arch Linux)       |
+---------------------------------------------------------------+
                                |
      VB-Audio Virtual Cable (Win) / PhoneMic Virtual Mic (Linux)
```

* **Legacy (`PM01`–`PM03`)**: 4-byte magic (`PM01` 48 kHz, `PM02` 24 kHz, `PM03` 16 kHz) + 4-byte big-endian `seq` + 16-bit LE mono PCM.
* **Extended (`PM04`)**: 16-byte big-endian header (`PM04`, `seq`, `sample_rate`, `channels`, `format_code`, `flags`) + PCM payload (8/16/24-bit integer or 32-bit float, mono or stereo).

---

## Installation Process by Platform

### 1. Android (Native App)

**Option A: Install from GitHub Releases (Recommended)**
1. Download **`PhoneMic-debug.apk`** from the repository's **Releases** page onto your phone.
2. Open the APK and allow **Install unknown apps** when prompted.
3. Launch **PhoneMic** and grant **Microphone** permission (plus Camera if using QR pairing, Overlay if using the floating bubble, and Notifications on Android 13+).

**Option B: Build from Source**
```bash
git clone https://github.com/A-Taha28/PhoneMic.git
cd PhoneMic
gradle :app:assembleDebug
# Output APK: app/build/outputs/apk/debug/app-debug.apk
```
*(Requires JDK 21 and Android SDK 36.1.)*

---

### 2. Android via Termux (`phonemic` CLI)

**Option A: Install from GitHub Releases**
```bash
# Inside Termux:
curl -LO https://github.com/A-Taha28/PhoneMic/releases/latest/download/PhoneMic-Termux-CLI.tar.gz
tar -xzf PhoneMic-Termux-CLI.tar.gz
cd PhoneMic-Termux-CLI
bash setup_termux.sh
```

**Option B: Install from Source**
```bash
pkg update && pkg install -y git
git clone https://github.com/A-Taha28/PhoneMic.git
cd PhoneMic/termux_cli
bash setup_termux.sh
```

**After Setup in Termux:**
1. `setup_termux.sh` shows each optional package (`python`, `pulseaudio`, `sox`, `ffmpeg`, `termux-api`) and lets you choose what to install, then adds the `phonemic` command to `$PREFIX/bin`.
2. If Termux cannot access your microphone directly, install the **Termux:API** Android app from the **exact same source** as Termux (both F-Droid or both GitHub), install `pkg install termux-api ffmpeg`, allow **Microphone** in Android Settings -> Apps -> Termux:API, and run:
   ```bash
   phonemic permission
   phonemic diagnostic
   ```
3. Stream to your PC:
   ```bash
   phonemic --scan
   ```
4. Update Termux CLI anytime from GitHub:
   ```bash
   phonemic update          # check GitHub Releases (or git checkout) & update in place
   phonemic update --check  # check only without installing
   ```

---

### 3. Windows 10 / Windows 11 *(Tested)*

**Option A: Pre-built Bundle from Releases (Recommended)**
1. Install **[VB-Audio Virtual Cable](https://vb-audio.com/Cable/)** and reboot if prompted, then verify in Windows Sound Settings that **`CABLE Input`** is set to **48000 Hz**.
2. Download and extract **`PhoneMicReceiver-Windows.zip`** from **Releases**.
3. Run **`fix_firewall.bat`** (right-click -> Run as administrator) so Windows allows UDP/TCP port `5001` on Wi-Fi and USB tethering networks.
4. Launch **`PhoneMicReceiver.exe`** (or run `python phonemic_cli.py` for CLI-only mode).

**Option B: Run or Build from Source**
```bat
git clone https://github.com/A-Taha28/PhoneMic.git
cd PhoneMic\windows_receiver
start_receiver.bat
```
* `start_receiver.bat` checks Python (`3.10+`), installs `requirements.txt` (`numpy`, `sounddevice`, `customtkinter`, `pystray`, `pillow`) automatically, and opens the GUI.
* To compile a standalone executable yourself, run **`build_exe.bat`** (outputs `dist\PhoneMicReceiver.exe`) or compile `installer\PhoneMicReceiver.iss` with Inno Setup 6.

---

### 4. Arch Linux *(Tested)* & Other Linux Distros *(Untested)*

> **Note:** Tested only on **Arch Linux** with **PipeWire (`pipewire-pulse`)**. Other distributions (Ubuntu, Debian, Fedora, etc.) are **untested**.

**Option A: Pre-built Tarball from Releases**
```bash
tar -xzf PhoneMicReceiver-Linux.tar.gz
cd PhoneMicReceiver-Linux
./setup_linux.sh
./start_receiver.sh        # Or launch "PhoneMic Receiver" from your desktop app menu
```
*(You can also run the standalone `./PhoneMicReceiver` binary directly once `portaudio` and `pipewire-pulse` are installed.)*

**Option B: Arch Linux Package (`PKGBUILD`) from Source**
```bash
git clone https://github.com/A-Taha28/PhoneMic.git
cd PhoneMic/windows_receiver/linux
makepkg -si
phonemic-receiver          # GUI receiver
# or: phonemic-cli         # Standalone CLI receiver
```
*(Or without AUR/makepkg, run `./setup_linux.sh && ./start_receiver.sh` inside `PhoneMic/windows_receiver`.)*

**Firewall Note (Arch / Linux):** If UFW or `firewalld` is active, click **Configure Firewall** inside PhoneMic Receiver or allow UDP/TCP port `5001` (plus UDP `5002` for Voice Chat):
```bash
sudo ufw allow 5001/udp && sudo ufw allow 5001/tcp && sudo ufw allow 5002/udp
# or with firewalld:
sudo firewall-cmd --add-port=5001/udp --add-port=5001/tcp --add-port=5002/udp --permanent && sudo firewall-cmd --reload
```

---

### 5. Standalone CLI Receiver Only (`phonemic_cli.py`)
*(Works on Windows 10/11 and Arch Linux; other Linux/macOS setups are untested.)*

```bash
pip install numpy sounddevice
cd PhoneMic/windows_receiver
python3 phonemic_cli.py
# Press M to monitor headphones, P to mute/unmute synced phones, X to toggle Sum/Auto-Duck
```

---

## License
This project is open-source and available under the MIT License.
