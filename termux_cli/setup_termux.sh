#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX_DIR="${PREFIX:-/data/data/com.termux/files/usr}"
BIN_DIR="$PREFIX_DIR/bin"

echo "==> PhoneMic Termux CLI Setup"
echo
echo "Packages PhoneMic uses in Termux:"
echo "  - python      (Required)    Runs the zero-pip CLI streamer"
echo "  - pulseaudio  (Recommended) Lowest-latency 10 ms live mic capture (OpenSL ES)"
echo "  - sox         (Fallback)    Lightweight raw PCM capture pipe"
echo "  - ffmpeg      (Recommended) Required decoder for Termux:API mic bridge"
echo "  - termux-api  (Bridge/Lock) Mic streaming via Termux:API app, wake-lock & telemetry"
echo

if command -v pkg >/dev/null 2>&1; then
    echo "Do you want to install dependencies now?"
    echo "  [1] Recommended (python + pulseaudio + sox)"
    echo "  [2] Full        (python + pulseaudio + sox + ffmpeg + termux-api)"
    echo "  [3] Minimal     (python only)"
    echo "  [N] Skip package installation"
    read -r -p "Select [1/2/3/N]: " CHOICE || CHOICE="n"
    case "${CHOICE,,}" in
        1|y|yes)
            pkg update -y || true
            pkg install -y python pulseaudio sox || pkg install -y python pulseaudio
            ;;
        2)
            pkg update -y || true
            pkg install -y python pulseaudio sox ffmpeg termux-api || pkg install -y python pulseaudio
            ;;
        3)
            pkg update -y || true
            pkg install -y python
            ;;
        *)
            echo "==> Skipped pkg install."
            ;;
    esac
else
    echo "Warning: 'pkg' not found. Install python3 and pulseaudio/sox manually if needed."
fi

if command -v pulseaudio >/dev/null 2>&1 && command -v pactl >/dev/null 2>&1; then
    if ! pactl info >/dev/null 2>&1; then
        echo "==> Starting PulseAudio with OpenSL ES microphone module..."
        pulseaudio --start --load="module-sles-source" --exit-idle-time=-1 || pulseaudio --start --exit-idle-time=-1 || true
    fi
fi

chmod +x "$SCRIPT_DIR/phonemic" "$SCRIPT_DIR/phonemic_termux.py"
if [ -d "$BIN_DIR" ] && [ -w "$BIN_DIR" ]; then
    cat > "$BIN_DIR/phonemic" <<EOF
#!/usr/bin/env sh
exec python3 "$SCRIPT_DIR/phonemic" "\$@"
EOF
    chmod +x "$BIN_DIR/phonemic"

    cat > "$BIN_DIR/phonemic-termux" <<EOF
#!/usr/bin/env sh
exec python3 "$SCRIPT_DIR/phonemic" "\$@"
EOF
    chmod +x "$BIN_DIR/phonemic-termux"
    echo "==> Installed command: phonemic (and compatibility alias phonemic-termux)"
fi

echo
python3 "$SCRIPT_DIR/phonemic" diagnostic --no-scan --no-mic || true
echo
echo "Done! Next steps:"
echo "  phonemic permission   # Check / grant Android Microphone access"
echo "  phonemic config       # Open easy settings menu"
echo "  phonemic --scan       # Find your PC receiver & start streaming"
