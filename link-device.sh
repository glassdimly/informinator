#!/bin/bash
# Helper script to link signal-cli as a secondary device for Informinator
# Usage: ./link-device.sh [bot_number]
# Examples:
#   ./link-device.sh       # Link bot 1 (default)
#   ./link-device.sh 2     # Link bot 2
#   ./link-device.sh 3     # Link bot 3

set -e

BOT_NUM="${1:-}"
if [ -n "$BOT_NUM" ] && [ "$BOT_NUM" != "1" ]; then
    CONFIG_DIR="./signal-cli-config-${BOT_NUM}"
    BOT_NAME="Informinator-${BOT_NUM}"
else
    CONFIG_DIR="./signal-cli-config"
    BOT_NAME="Informinator"
fi

echo "======================================================================"
echo "${BOT_NAME} - Signal Device Linking"
echo "======================================================================"
echo ""
echo "Config directory: ${CONFIG_DIR}"
echo "This will generate a QR code you can scan with your phone."
echo ""
echo "Requires qrencode. Install with:"
echo "  macOS:  brew install qrencode"
echo "  Linux:  sudo apt install qrencode (or dnf/pacman)"
echo "  WSL2:   sudo apt install qrencode"
echo ""
echo "Starting linking process (you'll have 60 seconds once QR appears)..."
echo ""

# Check if qrencode is installed first
if ! command -v qrencode &> /dev/null; then
    echo "ERROR: qrencode not found."
    echo "Install with:"
    echo "  macOS:  brew install qrencode"
    echo "  Linux:  sudo apt install qrencode"
    echo "  WSL2:   sudo apt install qrencode"
    exit 1
fi

# Run signal-cli link and stream output in real-time
docker-compose run --rm -v "${CONFIG_DIR}:/signal-cli-config" informinator signal-cli --config /signal-cli-config link -n "${BOT_NAME}" 2>&1 | while IFS= read -r line; do
    if [[ "$line" =~ sgnl://linkdevice ]]; then
        URI=$(echo "$line" | grep -o 'sgnl://linkdevice[^[:space:]]*')

        echo ""
        echo "======================================================================"
        echo "SCAN THIS QR CODE NOW - YOU HAVE 60 SECONDS!"
        echo "======================================================================"
        echo ""
        echo "$URI" | qrencode -t ansiutf8
        echo ""
        echo "======================================================================"
        echo "On your phone:"
        echo "1. Open Signal"
        echo "2. Settings -> Linked Devices -> +"
        echo "3. Scan the QR code above NOW!"
        echo "======================================================================"
        echo ""
        echo "Waiting for you to scan (will timeout in ~60 seconds)..."
    fi
    echo "$line" >&2
done
