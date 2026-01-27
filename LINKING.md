# Signal Registration Guide

This guide explains how to set up signal-cli for Informinator using either **primary registration** (recommended for production) or **secondary device linking** (for development/testing).

## Which Method Should I Use?

### Primary Registration (Recommended)
- Bot **owns** a dedicated phone number
- Best for **production** deployments
- Requires a separate phone number (SIM, Google Voice, Twilio, etc.)
- Bot receives SMS verification codes directly
- No dependency on another device

### Secondary Device Linking
- Bot links to an **existing** Signal account
- Good for **development** or testing
- Your phone remains the primary device
- Bot works alongside Signal Desktop
- Requires scanning a QR code from your phone

**For production use, register the bot as a primary device with a dedicated phone number.**

---

## Option A: Primary Registration (Recommended)

Register the bot as the primary device on a dedicated phone number.

### Prerequisites
- A dedicated phone number for the bot (not your personal number)
- Ability to receive SMS on that number
- Docker images built (`docker-compose build`)

### Step 1: Run the Registration Script

```bash
./register-primary.sh +1XXXXXXXXXX
```

Replace `+1XXXXXXXXXX` with your bot's phone number in international format.

For multi-bot setups:
```bash
./register-primary.sh +1XXXXXXXXXX 2   # Bot 2
./register-primary.sh +1XXXXXXXXXX 3   # Bot 3
```

### Step 2: Solve the Captcha

The script will prompt you to:

1. Go to https://signalcaptchas.org/registration/generate.html
2. Complete the captcha challenge
3. Right-click "Open Signal" and copy the link
4. The link looks like: `signalcaptcha://signal-hcaptcha...`
5. Copy it to your clipboard and press Enter

### Step 3: Enter Verification Code

Signal will send an SMS to your bot's phone number. Enter the 6-digit code when prompted.

### Step 4: Verify

```bash
docker-compose run --rm informinator python -m src.main status
```

You should see registration confirmed.

### Cross-Platform Notes

The `register-primary.sh` script uses `pbpaste` (macOS) to read the captcha from clipboard.

**Linux:** Replace `pbpaste` with:
```bash
xclip -selection clipboard -o
```

**Windows:** Run the script in WSL2, or manually copy/paste the captcha token when prompted.

---

## Option B: Secondary Device Linking

Link the bot as a secondary device to an existing Signal account.

### Prerequisites
- Signal installed and working on your iPhone/Android
- Informinator Docker image built (`docker-compose build`)

### Step 1: Clear Any Existing Registration

If you previously ran `setup`, clear it first:

```bash
rm -rf signal-cli-config/data/*
```

### Step 2: Run the Link Command

```bash
docker-compose run --rm informinator python -m src.main link
```

You'll see:
```
======================================================================
Signal Device Linking
======================================================================

Phone Number: +1XXXXXXXXXX
Device Name: Informinator

Continue? (yes/no):
```

Type `yes` and press Enter.

### Step 3: Generate QR Code

The command will output a linking URI:
```
sgnl://linkdevice?uuid=xxxxx&pub_key=yyyyy
```

**Copy this entire URI** and convert it to a QR code:

#### Option A: Online QR Generator (All Platforms)

1. Go to https://www.qr-code-generator.com/
2. Select "URL" type
3. Paste the `sgnl://linkdevice?...` URI
4. Generate the QR code

#### Option B: Command Line

**macOS:**
```bash
brew install qrencode
qrencode -t ansiutf8 'sgnl://linkdevice?uuid=xxxxx&pub_key=yyyyy'
```

**Linux (Debian/Ubuntu):**
```bash
sudo apt-get install qrencode
qrencode -t ansiutf8 'sgnl://linkdevice?uuid=xxxxx&pub_key=yyyyy'
```

**Linux (Fedora):**
```bash
sudo dnf install qrencode
qrencode -t ansiutf8 'sgnl://linkdevice?uuid=xxxxx&pub_key=yyyyy'
```

**Windows (WSL2):**
```bash
sudo apt install qrencode
qrencode -t ansiutf8 'sgnl://linkdevice?uuid=xxxxx&pub_key=yyyyy'
```

**Windows (PowerShell):** Use the online QR generator or install via WSL2.

### Step 4: Scan with Your Phone

On your iPhone/Android:

1. Open **Signal**
2. Tap **Settings** (or your profile picture)
3. Tap **Linked Devices**
4. Tap the **+** button
5. **Scan the QR code**

You'll see "Informinator" appear in your linked devices list.

### Step 5: Verify

```bash
docker-compose run --rm informinator python -m src.main status
```

You should see registration confirmed with your groups listed.

---

## Using the Linked Device

Once linked, Informinator can:
- Receive messages and membership events from all your groups
- Send messages and reactions to groups and individuals
- Forward DMs between lobby users and control rooms
- Relay attachments (images, files, voice messages)

What linked devices **cannot** do:
- Register new devices (only primary can)
- Unlink other devices (only primary can)
- Receive SMS verification codes

---

## Troubleshooting

### "Linking URI expired"

The URI is only valid for ~90 seconds. Run the `link` command again and have your phone ready.

### "Invalid QR code" when scanning

- Ensure you copied the **entire** `sgnl://linkdevice?...` URI
- No extra spaces or line breaks
- Use a fresh QR code (don't reuse old ones)

### Phone not showing linked device

After scanning, check Signal → Settings → Linked Devices. If "Informinator" isn't listed:
- Try linking again
- Ensure your phone has internet connectivity
- Restart the Signal app

### signal-cli shows "not registered"

After linking, run a quick sync:
```bash
docker-compose run --rm informinator python -m src.main status
```

If still not working, clear and re-link:
```bash
docker-compose down
rm -rf signal-cli-config/*
docker-compose run --rm informinator python -m src.main link
```

---

## Managing Linked Devices

### View Linked Devices

On your phone: Signal → Settings → Linked Devices

### Unlink Informinator

**On your phone:**
1. Signal → Settings → Linked Devices
2. Tap "Informinator"
3. Tap "Unlink Device"

**Clean up locally:**
```bash
docker-compose down
rm -rf signal-cli-config/*
```

---

## When You Accidentally Registered Instead

If you ran `setup` and it kicked out your phone:

1. Re-register Signal on your phone (it will become primary again)
2. Clear the orphaned registration:
   ```bash
   rm -rf signal-cli-config/data/*
   ```
3. Follow the linking process above

---

## Transferring to Another Machine

The linked device registration lives in `signal-cli-config/`:

```bash
# On source machine
tar -czf signal-linked-device.tar.gz signal-cli-config/

# On destination machine
tar -xzf signal-linked-device.tar.gz
docker-compose run --rm informinator python -m src.main status
```

---

## Summary

| Action | Command | Result |
|--------|---------|--------|
| **Register as primary** | `./register-primary.sh +1XXXXXXXXXX` | Bot owns the phone number |
| **Link as secondary** | `docker-compose run --rm informinator python -m src.main link` | Adds bot to existing account |
| **Check status** | `docker-compose run --rm informinator python -m src.main status` | Shows registration info |
| **Clear registration** | `rm -rf signal-cli-config/data/*` | Removes Signal data |

For production, use primary registration with a dedicated phone number.
