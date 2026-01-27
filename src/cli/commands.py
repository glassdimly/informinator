"""CLI commands for Informinator."""

import click
import logging
import os
import time
import threading
from pathlib import Path

from ..signal.cli_wrapper import SignalCLI
from ..signal.setup import SetupWizard
from ..signal.sse_client import SignalSSEClient, SignalMessage, is_bot_mentioned, extract_text_after_mentions
from ..database.repository import DatabaseRepository
from ..relay.engine import RelayEngine
from ..relay.session_manager import SessionManager
from ..commands.handler import CommandHandler

logger = logging.getLogger(__name__)


@click.group()
@click.pass_context
def cli(ctx):
    """Informinator - Signal relay bot connecting lobby rooms to control rooms."""
    ctx.ensure_object(dict)


@cli.command()
@click.option('--phone', envvar='SIGNAL_PHONE_NUMBER', required=True, help='Phone number to register')
@click.option('--config-dir', envvar='SIGNAL_CLI_CONFIG_DIR', default='/signal-cli-config', help='Signal-CLI config directory')
@click.option('--voice', is_flag=True, help='Use voice call instead of SMS')
def setup(phone, config_dir, voice):
    """Set up Signal-CLI registration."""
    click.echo("Starting Signal-CLI setup...")

    wizard = SetupWizard(phone, config_dir)
    success = wizard.run_setup(use_voice=voice)

    if success:
        click.echo("\n Setup completed successfully!")
    else:
        click.echo("\n Setup failed. Please try again.")
        exit(1)


@cli.command()
@click.option('--phone', envvar='SIGNAL_PHONE_NUMBER', required=True, help='Phone number')
@click.option('--config-dir', envvar='SIGNAL_CLI_CONFIG_DIR', default='/signal-cli-config', help='Signal-CLI config directory')
def status(phone, config_dir):
    """Check Signal-CLI setup status."""
    wizard = SetupWizard(phone, config_dir)
    wizard.display_status()


@cli.command()
@click.option('--phone', envvar='SIGNAL_PHONE_NUMBER', required=True, help='Phone number')
@click.option('--config-dir', envvar='SIGNAL_CLI_CONFIG_DIR', default='/signal-cli-config', help='Signal-CLI config directory')
@click.option('--name', default='informinator', help='Name for this linked device')
def link(phone, config_dir, name):
    """Link signal-cli as a secondary device to your existing Signal account.

    This command generates a linking URI that must be converted to a QR code
    and scanned with your primary Signal device (iPhone/Android).
    """
    click.echo("\n" + "=" * 70)
    click.echo("Signal Device Linking")
    click.echo("=" * 70)
    click.echo(f"\nPhone Number: {phone}")
    click.echo(f"Device Name: {name}\n")

    click.echo("  IMPORTANT: This will link signal-cli as a SECONDARY device.")
    click.echo("   Your phone will remain your PRIMARY device.")
    click.echo("   Make sure you've removed any old registrations first!\n")

    confirm = input("Continue? (yes/no): ").strip().lower()
    if confirm not in ['yes', 'y']:
        click.echo("\n Linking cancelled.")
        return

    signal_cli = SignalCLI(phone, config_dir)

    try:
        click.echo("\nGenerating linking URI...")
        linking_uri = signal_cli.link_device(name)

        click.echo("\n" + "=" * 70)
        click.echo(" Linking URI Generated!")
        click.echo("=" * 70)
        click.echo(f"\n{linking_uri}\n")

        click.echo("=" * 70)
        click.echo("Next Steps:")
        click.echo("=" * 70)
        click.echo("\n1. GENERATE QR CODE:")
        click.echo("   Option A - Online:")
        click.echo("   Go to: https://www.qr-code-generator.com/")
        click.echo("   Select 'URL' type")
        click.echo(f"   Paste the URI above")
        click.echo("   Click 'Create QR Code'\n")

        click.echo("   Option B - Command Line (if you have qrencode):")
        click.echo(f"   qrencode -t ansiutf8 '{linking_uri}'\n")

        click.echo("2. SCAN WITH YOUR PHONE:")
        click.echo("   Open Signal on your iPhone/Android")
        click.echo("   Tap Settings -> Linked Devices")
        click.echo("   Tap the '+' button")
        click.echo("   Scan the QR code you generated\n")

        click.echo("3. VERIFY:")
        click.echo("   After scanning, run:")
        click.echo("   docker-compose run --rm informinator python -m src.main status\n")

        click.echo("=" * 70)
        click.echo("  Note: The linking URI expires after a few minutes!")
        click.echo("   Generate a new one if it expires.")
        click.echo("=" * 70 + "\n")

    except Exception as e:
        click.echo(f"\n Linking failed: {e}")
        logger.error(f"Linking failed: {e}")


@cli.command('accept-invite')
@click.option('--phone', envvar='SIGNAL_PHONE_NUMBER', required=True, help='Phone number')
@click.option('--config-dir', envvar='SIGNAL_CLI_CONFIG_DIR', default='/signal-cli-config', help='Signal-CLI config directory')
@click.option('--group-id', required=True, help='Group ID to accept invite for')
def accept_invite(phone, config_dir, group_id):
    """Accept a pending group invite."""
    signal_cli = SignalCLI(phone, config_dir)
    try:
        signal_cli.accept_group_invite(group_id)
        click.echo(f" Accepted invite for group: {group_id[:20]}...")
    except Exception as e:
        click.echo(f" Failed to accept invite: {e}")


@cli.command()
@click.option('--phone', envvar='SIGNAL_PHONE_NUMBER', required=True, help='Phone number')
@click.option('--config-dir', envvar='SIGNAL_CLI_CONFIG_DIR', default='/signal-cli-config', help='Signal-CLI config directory')
@click.option('--db-path', envvar='DB_PATH', default='/data/informinator.db', help='Database path')
@click.option('--auto-accept-invites/--no-auto-accept-invites', envvar='AUTO_ACCEPT_GROUP_INVITES', default=True)
def daemon(phone, config_dir, db_path, auto_accept_invites):
    """Run Informinator relay daemon.

    Connects to signal-cli daemon via SSE for real-time message reception.
    Relays DMs between lobby users and control room operators.
    """
    sse_host = os.getenv("SIGNAL_DAEMON_HOST", "informinator-signal-daemon")
    sse_port = int(os.getenv("SIGNAL_DAEMON_PORT", "8080"))

    click.echo("\n" + "=" * 70)
    click.echo("Informinator Relay Daemon")
    click.echo("=" * 70)
    click.echo(f"Phone: {phone}")
    click.echo(f"Signal Daemon: {sse_host}:{sse_port}")
    click.echo(f"Database: {db_path}")
    click.echo(f"Auto-accept invites: {auto_accept_invites}")
    click.echo("=" * 70 + "\n")

    # Initialize database
    db = DatabaseRepository(db_path)
    logger.info("Database initialized")

    # Initialize SSE client
    sse_client = SignalSSEClient(phone, sse_host, sse_port)

    # Wait for signal daemon to be ready
    logger.info("Waiting for signal daemon...")
    while not sse_client.is_daemon_running():
        time.sleep(2)
    logger.info("Signal daemon is ready")

    # Get bot's own UUID
    bot_uuid = sse_client.get_own_uuid()
    if bot_uuid:
        logger.info(f"Bot UUID: {bot_uuid[:12]}...")
    else:
        logger.warning("Could not determine bot UUID - @mention detection may not work")

    # Sync groups
    _sync_groups(sse_client, db)

    # Accept any pending group invites
    if auto_accept_invites:
        _accept_pending_invites(sse_client, db)

    # Retry UUID detection if it failed before (bot may now be in a group)
    if not bot_uuid:
        bot_uuid = sse_client.get_own_uuid()
        if bot_uuid:
            logger.info(f"Bot UUID (after invite accept): {bot_uuid[:12]}...")

    # Initialize relay components
    session_manager = SessionManager(db)
    relay_engine = RelayEngine(sse_client, db, session_manager)
    command_handler = CommandHandler(sse_client, db, relay_engine)

    # Start periodic cleanup (relay mappings older than 72h)
    _start_cleanup_timer(db)

    # Message handler
    def handle_message(msg: SignalMessage):
        try:
            # Skip our own messages
            if msg.source_uuid == sse_client.get_own_uuid():
                return

            # Auto-accept group invites at runtime
            if auto_accept_invites and msg.group_id:
                group = db.get_group_by_id(msg.group_id)
                if not group:
                    # New group we haven't seen - likely an invite
                    logger.info(f"Received event for unknown group {msg.group_id[:20]}...")
                    if sse_client.accept_group_invite(msg.group_id):
                        db.create_group(msg.group_id, msg.group_name or "Unknown")
                        # Refresh UUID from this group (may differ from getUserStatus)
                        sse_client.refresh_uuid_from_group(msg.group_id)

            # Handle group membership changes
            if msg.group_update:
                _handle_group_update(msg, relay_engine, sse_client)
                return

            # Route DMs (use source_uuid as primary identifier)
            if not msg.group_id:
                sender_id = msg.source_number or msg.source_uuid
                if msg.message:
                    # Check if it's a command in DM
                    if msg.message.strip().startswith("/"):
                        is_admin = False  # DM commands don't need admin check
                        command_handler.handle_command(
                            command_text=msg.message.strip(),
                            group_id=None,
                            sender_uuid=msg.source_uuid,
                            sender_number=sender_id,
                            timestamp=msg.timestamp,
                            is_admin=is_admin,
                        )
                    else:
                        # Regular DM - relay to control room
                        relay_engine.handle_dm(
                            sender_uuid=msg.source_uuid,
                            sender_number=sender_id,
                            sender_name=msg.source_name,
                            message_text=msg.message,
                            timestamp=msg.timestamp,
                            attachments=msg.attachments if msg.attachments else None,
                        )
                elif msg.attachments:
                    # Attachment-only DM (no text)
                    relay_engine.handle_dm(
                        sender_uuid=msg.source_uuid,
                        sender_number=sender_id,
                        sender_name=msg.source_name,
                        message_text=None,
                        timestamp=msg.timestamp,
                        attachments=msg.attachments,
                    )
                return

            # Group message handling - use current UUID (may have been refreshed)
            current_uuid = sse_client.get_own_uuid()
            mentioned = is_bot_mentioned(msg.mentions, current_uuid)

            if mentioned and msg.message:
                # Extract command text after @mention
                command_text = extract_text_after_mentions(msg.message, msg.mentions)
                if command_text.strip().startswith("/"):
                    # It's a command
                    is_admin = _is_group_admin(sse_client, msg.group_id, msg.source_uuid, msg.source_number)
                    command_handler.handle_command(
                        command_text=command_text.strip(),
                        group_id=msg.group_id,
                        sender_uuid=msg.source_uuid,
                        sender_number=msg.source_number,
                        timestamp=msg.timestamp,
                        is_admin=is_admin,
                    )
                return

            # Check if this is a reply in a control room
            if msg.quote and msg.group_id:
                quoted_timestamp = msg.quote.get("id") or msg.quote.get("timestamp")
                if quoted_timestamp:
                    relay_engine.handle_reply_in_control(
                        control_group_id=msg.group_id,
                        reply_text=msg.message or "",
                        quoted_timestamp=quoted_timestamp,
                        sender_uuid=msg.source_uuid,
                        timestamp=msg.timestamp,
                        attachments=msg.attachments if msg.attachments else None,
                    )
                    return

            # Regular message in a lobby - guide user to DM the bot
            if msg.group_id and msg.message:
                room_pair = db.get_room_pair_by_lobby(msg.group_id)
                if room_pair:
                    sse_client.send_message(
                        message="DM me directly or type /dm to communicate privately.",
                        group_id=msg.group_id,
                    )

        except Exception as e:
            logger.error(f"Error handling message: {e}", exc_info=True)

    # Start SSE streaming
    logger.info("Starting SSE message stream...")
    sse_client.add_handler(handle_message)
    sse_client._running = True

    try:
        # Run in main thread with reconnection
        reconnect_delay = 1
        while True:
            try:
                for msg in sse_client.stream_messages():
                    for handler in sse_client._handlers:
                        try:
                            handler(msg)
                        except Exception as e:
                            logger.error(f"Handler error: {e}", exc_info=True)
                reconnect_delay = 1
            except KeyboardInterrupt:
                raise
            except Exception as e:
                logger.error(f"SSE connection error: {e}")
                time.sleep(reconnect_delay)
                reconnect_delay = min(reconnect_delay * 2, 60)
                logger.info(f"Reconnecting to SSE stream...")
    except KeyboardInterrupt:
        logger.info("Daemon shutting down...")
        sse_client._running = False


def _sync_groups(signal_client: SignalSSEClient, db: DatabaseRepository):
    """Sync Signal groups to database."""
    try:
        groups = signal_client.list_groups()
        for group in groups:
            group_id = group.get("id")
            name = group.get("name", "Unknown")
            if group_id:
                db.create_group(group_id, name)
        logger.info(f"Synced {len(groups)} groups")
    except Exception as e:
        logger.warning(f"Failed to sync groups: {e}")


def _accept_pending_invites(signal_client: SignalSSEClient, db: DatabaseRepository):
    """Accept any pending group invites at startup."""
    try:
        groups = signal_client.list_groups()
        for group in groups:
            is_member = group.get("isMember", True)
            if not is_member:
                group_id = group.get("id")
                group_name = group.get("name", "Unknown")
                if group_id:
                    logger.info(f"Found pending invite for group {group_id[:20]}...")
                    if signal_client.accept_group_invite(group_id):
                        db.create_group(group_id, group_name)
    except Exception as e:
        logger.warning(f"Failed to check pending invites: {e}")


def _is_group_admin(signal_client, group_id: str, sender_uuid: str, sender_number: str = None) -> bool:
    """Check if a sender is an admin of a Signal group."""
    try:
        groups = signal_client.list_groups()
        for group in groups:
            if group.get('id') == group_id:
                admins = group.get('admins', [])
                for admin in admins:
                    if admin.get('uuid') == sender_uuid:
                        return True
                    if sender_number and admin.get('phone_number') == sender_number:
                        return True
                return False
        return False
    except Exception as e:
        logger.warning(f"Failed to check admin status: {e}")
        return False


def _handle_group_update(msg: SignalMessage, relay_engine: RelayEngine, signal_client: SignalSSEClient):
    """Handle group membership change events.

    Signal-cli sends type "UPDATE" for all membership changes.
    We detect joins/leaves by comparing the current member list with active sessions.
    """
    group_update = msg.group_update
    if not group_update or not msg.group_id:
        return

    update_type = group_update.get("type")

    if update_type == "MEMBER_ADDED":
        members_added = group_update.get("membersAdded", [])
        for member in members_added:
            user_uuid = member.get("uuid")
            user_name = member.get("name") or member.get("profileName")
            user_number = member.get("number")
            if user_uuid:
                relay_engine.handle_member_joined(
                    group_id=msg.group_id,
                    user_uuid=user_uuid,
                    user_name=user_name,
                    user_number=user_number,
                )

    elif update_type == "MEMBER_REMOVED":
        members_removed = group_update.get("membersRemoved", [])
        for member in members_removed:
            user_uuid = member.get("uuid")
            if user_uuid:
                relay_engine.handle_member_left(
                    group_id=msg.group_id,
                    user_uuid=user_uuid,
                )

    elif update_type == "UPDATE":
        _handle_generic_group_update(
            msg.group_id, relay_engine, signal_client,
            source_uuid=msg.source_uuid,
            source_number=msg.source_number,
            source_name=msg.source_name,
        )


def _handle_generic_group_update(
    group_id: str, relay_engine: RelayEngine, signal_client: SignalSSEClient,
    source_uuid: str = None, source_number: str = None, source_name: str = None,
):
    """Handle a generic group UPDATE by comparing current members with active sessions.

    Uses SSE event source info to resolve member details,
    since listGroups doesn't reliably include phone numbers or profile names.
    """
    room_pair = relay_engine.db.get_room_pair_by_lobby(group_id)
    if not room_pair:
        return

    try:
        groups = signal_client.list_groups()
        current_members = {}
        for group in groups:
            if group.get("id") == group_id:
                for member in group.get("members", []):
                    uuid = member.get("uuid")
                    if uuid:
                        current_members[uuid] = member
                break

        if not current_members:
            return

        bot_uuid = signal_client.get_own_uuid()

        # Get active sessions for this pair
        active_sessions = relay_engine.db.get_active_sessions_for_pair(room_pair.id)
        session_uuids = {s.user_uuid for s in active_sessions}

        # Update existing sessions with source info if they're missing details
        if source_number:
            for session in active_sessions:
                if session.user_uuid == source_uuid and not session.user_number:
                    updates = {"user_number": source_number}
                    if source_name and not session.user_name:
                        updates["user_name"] = source_name
                    relay_engine.db.update_session(session.id, **updates)
                    logger.info(f"Updated existing session {session.id} with source info")

        # Detect new members (in group but no active session)
        new_member_uuids = []
        for uuid in current_members:
            if uuid == bot_uuid:
                continue
            if uuid not in session_uuids:
                new_member_uuids.append(uuid)

        for uuid in new_member_uuids:
            member = current_members[uuid]
            # Resolve phone number and name for the new member
            user_number = member.get("number")
            user_name = member.get("name") or member.get("profileName")

            # Use source info from the SSE event only if UUID matches directly
            # (source is the person who triggered the event, not necessarily the new member)
            if uuid == source_uuid:
                user_number = user_number or source_number
                user_name = user_name or source_name

            logger.info(
                f"Detected new member {uuid[:8]}... in lobby {group_id[:20]}... "
                f"(name={user_name}, number={'yes' if user_number else 'no'})"
            )
            relay_engine.handle_member_joined(
                group_id=group_id,
                user_uuid=uuid,
                user_name=user_name,
                user_number=user_number,
            )

        # Detect departed members (have active session but not in group)
        for session in active_sessions:
            if session.user_uuid not in current_members:
                logger.info(f"Detected departed member {session.user_uuid[:8]}... from lobby {group_id[:20]}...")
                relay_engine.handle_member_left(
                    group_id=group_id,
                    user_uuid=session.user_uuid,
                )

    except Exception as e:
        logger.error(f"Error handling group update for {group_id[:20]}...: {e}")


def _start_cleanup_timer(db: DatabaseRepository):
    """Start periodic cleanup of old relay mappings."""
    ttl_hours = int(os.getenv("RELAY_MAPPING_TTL_HOURS", "72"))

    def cleanup():
        while True:
            time.sleep(3600)  # Every hour
            try:
                count = db.cleanup_old_mappings(hours=ttl_hours)
                if count > 0:
                    logger.info(f"Cleaned up {count} old relay mappings")
            except Exception as e:
                logger.error(f"Cleanup error: {e}")

    thread = threading.Thread(target=cleanup, daemon=True)
    thread.start()
    logger.info(f"Relay mapping cleanup timer started (hourly, TTL={ttl_hours}h)")
