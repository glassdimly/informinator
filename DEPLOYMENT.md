# Deployment Guide

This guide covers deploying Informinator on different platforms.

## Prerequisites

- Docker and Docker Compose installed
- A Signal account with a phone number for the bot
- Access to the Signal app on your phone (for linking)

## Quick Setup

### 1. Configure Environment

```bash
cp .env.example .env
# Edit with any text editor:
#   macOS/Linux: nano .env
#   Windows: notepad .env
```

Set at minimum:
```env
SIGNAL_PHONE_NUMBER=+1XXXXXXXXXX  # Your bot's phone number
ENCRYPTION_KEY=your-generated-key-here
```

Generate an encryption key:
```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

### 2. Build

```bash
docker-compose build
```

### 3. Link Signal Account

```bash
docker-compose run --rm informinator python -m src.main link
```

Follow the QR code instructions. See [LINKING.md](LINKING.md) for details.

### 4. Start

```bash
docker-compose up -d
```

### 5. Configure Room Pairs

In your Signal groups:
1. Add the bot to both groups
2. In the lobby group: `@Informinator /setup lobby`
3. In the control group: `@Informinator /setup control`

---

## Docker Compose Services

The `docker-compose.yml` runs the core services:
- `informinator-signal-daemon` - signal-cli HTTP daemon (SSE + JSON-RPC)
- `informinator` - Relay bot daemon

This is all you need for the message relay to work.

---

## Platform-Specific Notes

### Windows

1. Install [Docker Desktop for Windows](https://docs.docker.com/desktop/install/windows-install/)
2. Clone the repository and open PowerShell in that directory
3. Copy and edit the environment file:
   ```powershell
   copy .env.example .env
   notepad .env
   ```
4. Build and run:
   ```powershell
   docker-compose build
   docker-compose up -d
   ```

**For shell scripts** (linking, etc.), either:
- Use WSL2: `wsl ./link-device.sh`
- Or run the Docker commands directly (see script contents)

### macOS / Linux

Uses the default `docker-compose.yml`. No special configuration needed.

```bash
docker-compose up -d
docker-compose logs -f
```

### Linux Server (Ubuntu, Debian, etc.)

Same as above. For auto-start on boot:

```bash
# Using systemd
sudo tee /etc/systemd/system/informinator.service > /dev/null << 'EOF'
[Unit]
Description=Informinator Signal Relay
After=docker.service
Requires=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=/path/to/informinator
ExecStart=/usr/bin/docker-compose up -d
ExecStop=/usr/bin/docker-compose down

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl enable informinator
sudo systemctl start informinator
```

### NAS (Synology, QNAP, TrueNAS)

1. SSH into your NAS
2. Clone the repository to your Docker directory
3. Use the standard `docker-compose.yml`

```bash
cd /volume1/docker  # Synology example
git clone <repo-url> informinator
cd informinator
cp .env.example .env
vi .env  # or use nano, or edit via NAS web UI
docker-compose build
docker-compose run --rm informinator python -m src.main link
docker-compose up -d
```

**Permissions** (if needed):
```bash
sudo chown -R 1000:1000 data signal-cli-config
```

---

## Service Architecture

```
informinator-network
├── informinator-signal-daemon  (signal-cli HTTP daemon, port 8080 internal)
│   └── Healthcheck: JSON-RPC version endpoint
└── informinator                (relay bot, connects to signal daemon via SSE)
    └── Depends on: signal-daemon healthy
```

All services share the `informinator-network` Docker network. Volume mounts are project-local (`./data`, `./signal-cli-config`).

---

## Monitoring

### View Logs

```bash
# All services
docker-compose logs -f

# Specific service
docker-compose logs -f informinator
docker-compose logs -f informinator-signal-daemon
```

### Check Status

```bash
# Docker container status
docker-compose ps

# Signal registration status
docker-compose run --rm informinator python -m src.main status

# In any paired group
@Informinator /status
```

---

## Transferring Between Machines

### Move the Linked Device

The Signal linked device registration lives in `signal-cli-config/`. To move:

1. **On source machine:**
   ```bash
   docker-compose down
   tar -czf informinator-backup.tar.gz signal-cli-config/ data/ .env
   ```

2. **On destination machine:**
   ```bash
   tar -xzf informinator-backup.tar.gz
   docker-compose build
   docker-compose up -d
   ```

The linked device registration transfers with the config directory.

---

## Backup Strategy

Important files:
| File | Purpose | Consequence of Loss |
|------|---------|-------------------|
| `signal-cli-config/` | Signal linked device keys | Must re-link device |
| `data/informinator.db` | Room pair configs, sessions | Must re-setup all room pairs |
| `.env` | Configuration, encryption key | Cannot decrypt database |

**Recommended:**
- Back up all three regularly
- Store `ENCRYPTION_KEY` separately and securely
- The database is already encrypted at rest (safe for cloud backup)

---

## Updating

```bash
git pull
docker-compose build
docker-compose down && docker-compose up -d
```

Room pair configurations and Signal registration persist across updates via the mounted volumes.

---

## Troubleshooting

### Signal daemon won't start
```bash
docker-compose logs informinator-signal-daemon
# Common fix: re-link the device
docker-compose run --rm informinator python -m src.main link
```

### Bot not responding to commands
- Ensure the bot is @mentioned in the message
- Check that the bot account is a group admin (required for `/setup` commands)
- Verify the daemon is running: `docker-compose ps`

### Relay not working
- Check room pair status: `@Informinator /status` in both groups
- Ensure the user has an active session (joined the lobby)
- Check logs: `docker-compose logs -f informinator`

### Database encryption errors
- Verify `ENCRYPTION_KEY` in `.env` matches the key used to create the database
- If key is lost, delete `data/informinator.db` and re-setup room pairs
