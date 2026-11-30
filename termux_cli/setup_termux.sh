#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX_DIR="${PREFIX:-/data/data/com.termux/files/usr}"
BIN_DIR="$PREFIX_DIR/bin"

echo "==> PhoneMic Termux CLI Setup"

if command -v pkg >/dev/null 2>&1; then
    echo "==> Installing Termux packages (python, pulseaudio, sox)..."
    pkg update -y || true
    pkg install -y python pulseaudio sox || pkg install -y python pulseaudio
    if ! command -v termux-wake-lock >/dev/null 2>&1; then
        echo "==> Optional: attempting to install termux-api (requires Termux:API app for wake-lock/battery info)..."
        pkg install -y termux-api || true
    fi
else
    echo "Warning: 'pkg' not found. Ensure python3 and pulseaudio/sox are installed manually."
fi

if command -v pulseaudio >/dev/null 2>&1 && command -v pactl >/dev/null 2>&1; then
    if ! pactl info >/dev/null 2>&1; then
        echo "==> Starting PulseAudio with OpenSL ES microphone module..."
        pulseaudio --start --load="module-sles-source" --exit-idle-time=-1 || pulseaudio --start --exit-idle-time=-1 || true
    fi
fi

chmod +x "$SCRIPT_DIR/phonemic_termux.py"
if [ -d "$BIN_DIR" ] && [ -w "$BIN_DIR" ]; then
    cat > "$BIN_DIR/phonemic-termux" <<EOF
#!/usr/bin/env sh
exec python3 "$SCRIPT_DIR/phonemic_termux.py" "\$@"
EOF
    chmod +x "$BIN_DIR/phonemic-termux"
    echo "==> Installed command: phonemic-termux"
fi

echo
python3 "$SCRIPT_DIR/phonemic_termux.py" check || true
echo
echo "Done! Try: phonemic-termux --scan"
