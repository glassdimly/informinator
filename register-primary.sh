#!/bin/bash
# Register signal-cli as a primary device (bot owns the number)
# Usage: ./register-primary.sh <phone_number> [bot_number]
# Examples:
#   ./register-primary.sh +1XXXXXXXXXX       # Register bot 1 (default)
#   ./register-primary.sh +1XXXXXXXXXX 2     # Register bot 2
#   ./register-primary.sh +1XXXXXXXXXX 3     # Register bot 3
#
# Note: This script uses pbpaste (macOS) for clipboard access.
# On Linux, install xclip and replace pbpaste with: xclip -selection clipboard -o

set -e

if [ -z "$1" ]; then
    echo "Usage: ./register-primary.sh <phone_number> [bot_number]"
    echo "Example: ./register-primary.sh +1XXXXXXXXXX 2"
    exit 1
fi

PHONE="$1"
BOT_NUM="${2:-}"

if [ -n "$BOT_NUM" ] && [ "$BOT_NUM" != "1" ]; then
    CONFIG_DIR="./signal-cli-config-${BOT_NUM}"
    BOT_NAME="Informinator-${BOT_NUM}"
else
    CONFIG_DIR="./signal-cli-config"
    BOT_NAME="Informinator"
fi

# Ensure config dir exists
mkdir -p "$CONFIG_DIR"

echo "======================================================================"
echo "${BOT_NAME} - Signal Primary Device Registration"
echo "======================================================================"
echo ""
echo "Phone: $PHONE"
echo "Config: $CONFIG_DIR"
echo ""

# Step 1: Get captcha first
echo "Step 1: Solve captcha"
echo ""
echo "Go to: https://signalcaptchas.org/registration/generate.html"
echo ""
echo "After solving, right-click 'Open Signal' and copy the link."
echo "It starts with: signalcaptcha://signal-hcaptcha..."
echo ""
echo "Copy it to your clipboard, then press Enter."
read -r -p "Press Enter when token is in clipboard... "
CAPTCHA=$(pbpaste)
echo "Got token: ${CAPTCHA:0:40}..."

echo ""
echo "Registering with captcha..."
echo ""

docker-compose run --rm --no-deps -v "${CONFIG_DIR}:/signal-cli-config" informinator-signal-daemon \
    signal-cli --config /signal-cli-config -a "$PHONE" register --captcha "$CAPTCHA"

echo ""
echo "======================================================================"
echo "Check your phone for the SMS verification code!"
echo "======================================================================"
echo ""
read -r -p "Enter the verification code: " CODE

echo ""
echo "Step 2: Verifying code..."
echo ""

docker-compose run --rm --no-deps -v "${CONFIG_DIR}:/signal-cli-config" informinator-signal-daemon \
    signal-cli --config /signal-cli-config -a "$PHONE" verify "$CODE"

echo ""
echo "Step 3: Setting up profile..."
echo ""

docker-compose run --rm --no-deps -v "${CONFIG_DIR}:/signal-cli-config" informinator-signal-daemon \
    signal-cli --config /signal-cli-config -a "$PHONE" \
    updateProfile --given-name "${BOT_NAME}" \
    --about "Private relay bot. Type /help for commands."

echo ""
echo "======================================================================"
echo "Registration complete!"
echo "======================================================================"
echo ""
echo "You can now start the bot with:"
echo "  docker-compose up -d"
echo ""
