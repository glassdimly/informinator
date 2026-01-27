# Informinator

**Anonymous message relay for Signal** - connects multiple public-facing lobby rooms to a single private operator control room.

Informinator sits between paired Signal groups: **lobbies** (public-facing) and a **control room** (operators). Multiple lobbies can connect to one control room. People join any lobby, get greeted, and DM the bot. The bot relays DMs to the control room with the sender's identity (or a pseudonym in anonymous mode). Operators reply to relayed messages and the bot sends the reply back to the original sender.

**No messages are stored** - only routing metadata (relay mappings for reply detection, auto-cleaned after 72 hours).

**Contact**: Set your bot's phone number in `.env`

## How It Works

```
  Lobby A ─────┐
               │              Informinator Bot               Control Room
  Lobby B ─────┼─────────────→ Forwards DMs to      ────→  All messages from
               │               control room                 all lobbies
  Lobby C ─────┘              ←───────────────────────────  Operators reply
                              Relays back to sender
```

**Example flow:**
1. User joins Lobby A → Bot greets them, notifies control: "[Lobby A] Alice joined"
2. User DMs bot → Bot forwards to control: "[Lobby A] Alice: I need help"
3. Operator quotes and replies → Bot DMs the reply back to Alice

### Key Features

- **Room Pairing**: Link lobby and control groups with `/setup lobby` and `/setup control`
- **Multiple Lobbies**: Connect multiple lobbies to a single control room
- **Message Relay**: User DMs are forwarded to control room, operator replies go back to users
- **Anonymous Mode**: Optional pseudonyms ("User A", "User B") hide real identities
- **Attachment Forwarding**: Images, files, voice messages relayed in both directions
- **Reply Detection**: Operators reply by quoting forwarded messages in the control room
- **Encrypted Database**: All metadata encrypted with SQLCipher

### What Gets Stored (encrypted with SQLCipher)

- Group names and IDs
- Room pair configurations (lobby/control mapping, greeting, anonymous mode)
- Active sessions (which users are in which lobbies)
- Relay mappings (timestamps for reply routing, auto-deleted after 72 hours)

### What NEVER Gets Stored

- Message content
- Attachments
- Phone numbers (used transiently for DM routing only)
- User profiles or names (only in active session memory)

## Prerequisites

### All Platforms
- **A dedicated phone number** for the bot (separate from your personal number)
  - Options: spare SIM card, Google Voice, Twilio, or other VoIP number
  - The bot will own this number as a primary Signal device

### Windows
- [Docker Desktop for Windows](https://docs.docker.com/desktop/install/windows-install/) (includes Docker Compose)
- WSL2 recommended for running shell scripts (or use PowerShell equivalents)

### macOS
- [Docker Desktop for Mac](https://docs.docker.com/desktop/install/mac-install/)

### Linux
- Docker and Docker Compose (`apt install docker.io docker-compose` or equivalent)

## Quick Start

### 1. Clone and Configure

```bash
git clone <repo-url> informinator
cd informinator

# Copy environment file
cp .env.example .env

# Edit .env and set your values:
# - SIGNAL_PHONE_NUMBER (your bot's number)
# - ENCRYPTION_KEY (generate with: python -c "import secrets; print(secrets.token_urlsafe(32))")
#
# Use any text editor:
#   macOS/Linux: nano .env
#   Windows: notepad .env
```

### 2. Build and Register

```bash
# Build the Docker images
docker-compose build
```

**Option A: Primary Device (Recommended for production)**

Register the bot as the primary device on a dedicated phone number:

```bash
./register-primary.sh +1XXXXXXXXXX
```

This requires solving a captcha and receiving an SMS verification code. See [LINKING.md](LINKING.md) for detailed instructions.

**Option B: Secondary Device (Development/testing)**

Link the bot as a secondary device to an existing Signal account:

```bash
docker-compose run --rm informinator python -m src.main link
```

This adds the bot alongside your phone. See [LINKING.md](LINKING.md) for QR code instructions.

**Verify registration:**
```bash
docker-compose run --rm informinator python -m src.main status
```

### 3. Start the Bot

```bash
# Start the daemon (SSE streaming mode)
docker-compose up -d

# Check logs
docker-compose logs -f
```

### 4. Set Up Room Pairs

In a Signal group you want as a **lobby**, send:
```
@Informinator /setup lobby
```

Then in a Signal group you want as the **control room**, send:
```
@Informinator /setup control
```

The bot will pair the two rooms. Users joining the lobby get greeted, and their DMs are forwarded to the control room.

## Commands

All commands require `@Informinator` mention in groups, or can be sent as DMs.

| Command | Description | Permission |
|---------|-------------|-----------|
| `/setup lobby` | Mark this group as a lobby | Admin |
| `/setup control` | Mark this group as a control room (pairs with pending lobby) | Admin |
| `/unpair` | Remove room pairing | Admin |
| `/status` | Show room role and pairing info | Anyone |
| `/anonymous on\|off` | Toggle pseudonym mode | Admin |
| `/greeting [msg]` | Set/view the lobby greeting message | Admin |
| `/dm` | Bot DMs the sender (for lobby users) | Anyone |
| `/rejoin` | Bot re-invites admin to lobby (from control room) | Admin |
| `/help` | Show available commands | Anyone |

**Reactions**: Commands show acknowledgment via reactions (eyes → check/X).

## Architecture

- **Python 3.11**: Core application
- **signal-cli**: Signal messenger integration (SSE streaming + JSON-RPC)
- **SQLCipher**: Encrypted SQLite database
- **Docker Compose**: Multi-container deployment (signal daemon + relay bot)

## Configuration

### Environment Variables (.env)

**Required:**
```bash
SIGNAL_PHONE_NUMBER=+1XXXXXXXXXX      # Your bot's phone number
ENCRYPTION_KEY=your-secure-key-here  # Generate with secrets.token_urlsafe(32)
```

**Optional:**
```bash
DB_PATH=/data/informinator.db
SIGNAL_DAEMON_HOST=informinator-signal-daemon
SIGNAL_DAEMON_PORT=8080
BOT_NAME=Informinator
AUTO_ACCEPT_GROUP_INVITES=true
LOG_LEVEL=INFO
```

## Deployment

```bash
docker-compose up -d
```

Runs the signal daemon and Informinator relay bot.

See [DEPLOYMENT.md](DEPLOYMENT.md) for detailed deployment instructions.

## Docker Isolation

All Docker resources are prefixed with `informinator-` to prevent conflicts with other bots on the same host:

| Service | Container Name |
|---------|---------------|
| `informinator-signal-daemon` | `informinator-signal-daemon` |
| `informinator` | `informinator-daemon` |

Network: `informinator-network`

## Troubleshooting

### "Not registered" error
```bash
docker-compose run --rm informinator python -m src.main link
```

### "No groups found"
Ensure the bot's Signal account is a member of the groups. Add the bot to groups from your phone.

### Encryption errors
Ensure `ENCRYPTION_KEY` is set in your `.env` file (at least 16 characters).

### Messages not relaying
```bash
# Check daemon logs
docker-compose logs -f informinator

# Verify room pair is set up
# Send /status in both lobby and control groups
```

### Signal daemon not connecting
```bash
# Check signal daemon health
docker-compose logs informinator-signal-daemon

# Restart all services
docker-compose down && docker-compose up -d
```

## Security

1. **Database Encryption**: All metadata encrypted with SQLCipher (AES-256)
2. **No Message Storage**: Messages pass through the bot, never persisted
3. **Transient Routing**: Relay mappings auto-deleted after 72 hours
4. **Anonymous Mode**: Optional pseudonyms hide user identities from operators
5. **Encrypted Signal**: Uses Signal's end-to-end encryption via signal-cli
6. **Docker Isolation**: Dedicated network prevents cross-container access

## Backup

Important files to back up:
1. `signal-cli-config/` - Signal linked device registration
2. `data/informinator.db` - Encrypted room pair configurations
3. `.env` - Configuration including ENCRYPTION_KEY

## Acknowledgments

This project was made with AI coding assistance from agentic development tools.

## License

This project is licensed under the MIT License - see the LICENSE file for details.
