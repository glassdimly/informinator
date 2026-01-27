"""Command handler for Informinator bot commands.

Handles @Informinator /command messages in Signal groups and DMs.
"""

import logging
from contextlib import contextmanager
from typing import Optional

from ..database.repository import DatabaseRepository
from ..relay.engine import RelayEngine

logger = logging.getLogger(__name__)


@contextmanager
def command_reaction(signal_client, target_author: str, timestamp: int,
                     group_id: str = None, recipient: str = None):
    """Context manager that sends reaction acknowledgments for commands.

    Sends 👀 on start, ✅ on success, ❌ on error.

    Args:
        signal_client: Signal client for sending reactions
        target_author: UUID of the message author (for targetAuthor param)
        timestamp: Timestamp of the message to react to
        group_id: Group ID if reacting in a group
        recipient: Phone number for DM reactions (only used if no group_id)
    """
    dm_recipient = recipient if not group_id else None
    try:
        signal_client.send_reaction("👀", target_author, timestamp, group_id=group_id,
                                    recipient=dm_recipient)
        yield
        signal_client.send_reaction("✅", target_author, timestamp, group_id=group_id,
                                    recipient=dm_recipient)
    except Exception as e:
        signal_client.send_reaction("❌", target_author, timestamp, group_id=group_id,
                                    recipient=dm_recipient)
        raise


class CommandHandler:
    """Handles @Informinator /command messages."""

    COMMANDS = {
        "/setup": "Configure room role: /setup lobby or /setup control",
        "/unpair": "Remove room pairing",
        "/status": "Show room role and pairing info",
        "/anonymous": "Toggle anonymous mode: /anonymous on|off",
        "/greeting": "Set greeting message: /greeting Your message here",
        "/dm": "Request bot to DM you (lobby users)",
        "/rejoin": "Re-add admin to lobby (control room only)",
        "/help": "Show available commands",
    }

    def __init__(self, signal_client, db: DatabaseRepository, relay_engine: RelayEngine):
        self.signal = signal_client
        self.db = db
        self.relay = relay_engine

    def handle_command(
        self,
        command_text: str,
        group_id: Optional[str],
        sender_uuid: str,
        sender_number: str,
        timestamp: int,
        is_admin: bool = False,
    ) -> bool:
        """Route and execute a command.

        Args:
            command_text: The command text (after @mention removal), e.g. "/setup lobby"
            group_id: Group ID if in a group, None if DM
            sender_uuid: UUID of the command sender
            sender_number: Phone number of the command sender
            timestamp: Message timestamp (for reactions)
            is_admin: Whether the sender is a group admin

        Returns:
            True if command was handled
        """
        command_text = command_text.strip()
        if not command_text.startswith("/"):
            return False

        parts = command_text.split(maxsplit=1)
        command = parts[0].lower()
        args = parts[1] if len(parts) > 1 else ""

        handlers = {
            "/setup": self._handle_setup,
            "/unpair": self._handle_unpair,
            "/status": self._handle_status,
            "/anonymous": self._handle_anonymous,
            "/greeting": self._handle_greeting,
            "/dm": self._handle_dm,
            "/rejoin": self._handle_rejoin,
            "/help": self._handle_help,
        }

        handler = handlers.get(command)
        if not handler:
            self.signal.send_reaction("❓", sender_uuid, timestamp, group_id=group_id,
                                      recipient=sender_number if not group_id else None)
            self._send_response(
                f"❓ Unknown command: {command}\nUse /help to see available commands.",
                group_id, sender_number,
            )
            return True

        with command_reaction(self.signal, sender_uuid, timestamp, group_id=group_id,
                              recipient=sender_number):
            handler(
                args=args,
                group_id=group_id,
                sender_uuid=sender_uuid,
                sender_number=sender_number,
                is_admin=is_admin,
            )

        return True

    def _send_response(self, message: str, group_id: Optional[str], sender_number: str):
        """Send a response to the appropriate destination."""
        if group_id:
            self.signal.send_message(message=message, group_id=group_id)
        else:
            self.signal.send_message(message=message, recipient=sender_number)

    def _handle_setup(self, args: str, group_id: Optional[str], sender_uuid: str,
                      sender_number: str, is_admin: bool, **kwargs):
        """Handle /setup lobby|control command."""
        if not group_id:
            self._send_response("ℹ️ This command must be used in a group.", None, sender_number)
            return

        if not is_admin:
            self._send_response("🔒 Only group admins can configure room roles.", group_id, sender_number)
            return

        role = args.strip().lower()
        if role not in ("lobby", "control"):
            self._send_response(
                "ℹ️ Usage: /setup lobby or /setup control\n\n"
                "Run /setup lobby in your lobby room first,\n"
                "then /setup control in your control room.",
                group_id, sender_number,
            )
            return

        if role == "lobby":
            self._setup_lobby(group_id, sender_uuid, sender_number)
        else:
            self._setup_control(group_id, sender_uuid, sender_number)

    def _setup_lobby(self, group_id: str, sender_uuid: str, sender_number: str):
        """Mark the current room as a lobby."""
        # Check if already configured
        existing_pair = self.db.get_room_pair_by_lobby(group_id)
        if existing_pair:
            self._send_response(
                "ℹ️ This room is already configured as a lobby.",
                group_id, sender_number,
            )
            return

        # Check if it's already a control room
        existing_control = self.db.get_room_pair_by_control(group_id)
        if existing_control:
            self._send_response(
                "ℹ️ This room is already configured as a control room.\n"
                "Use /unpair first to reconfigure.",
                group_id, sender_number,
            )
            return

        # Check if a control room already exists — auto-pair with it
        active_control = self.db.get_active_control_room()
        if active_control:
            self.db.create_room_pair(
                lobby_group_id=group_id,
                control_group_id=active_control.control_group_id,
                created_by=sender_uuid,
            )

            control_group = self.db.get_group_by_id(active_control.control_group_id)
            control_name = control_group.name if control_group else "control room"

            self._send_response(
                f"📥 Lobby configured!\n\n"
                f"🔗 Auto-paired with: {control_name}\n\n"
                f"Users who join this lobby can DM the bot.\n"
                f"Their messages will appear in the control room.",
                group_id, sender_number,
            )
            return

        # No control room exists yet — store as pending
        self.db.create_room_pair(
            lobby_group_id=group_id,
            control_group_id="__pending__",
            created_by=sender_uuid,
        )

        self._send_response(
            "📥 Lobby configured!\n\n"
            "Next step: go to your control room and run\n"
            "@Informinator /setup control",
            group_id, sender_number,
        )

    def _setup_control(self, group_id: str, sender_uuid: str, sender_number: str):
        """Mark the current room as the control room and pair with all pending lobbies."""
        # Check if already configured as this control room
        existing_pair = self.db.get_room_pair_by_control(group_id)
        if existing_pair:
            self._send_response(
                "ℹ️ This room is already configured as the control room.",
                group_id, sender_number,
            )
            return

        existing_lobby = self.db.get_room_pair_by_lobby(group_id)
        if existing_lobby:
            self._send_response(
                "ℹ️ This room is already configured as a lobby.\n"
                "Use /unpair first to reconfigure.",
                group_id, sender_number,
            )
            return

        # Enforce single control room
        active_control = self.db.get_active_control_room()
        if active_control:
            self._send_response(
                "⚠️ A control room is already configured.\n"
                "Only one control room is supported.\n"
                "Use /unpair in the existing control room first.",
                group_id, sender_number,
            )
            return

        # Find ALL pending lobbies and pair them with this control room
        pending_pairs = self.db.get_all_pending_pairs()

        if not pending_pairs:
            self._send_response(
                "ℹ️ No pending lobbies found.\n"
                "Run /setup lobby in your lobby room(s) first.",
                group_id, sender_number,
            )
            return

        # Complete pairing for all pending lobbies
        lobby_names = []
        for pair in pending_pairs:
            self.db.update_room_pair(pair.id, control_group_id=group_id)
            lobby_group = self.db.get_group_by_id(pair.lobby_group_id)
            lobby_names.append(lobby_group.name if lobby_group else pair.lobby_group_id[:12])

        lobby_list = "\n".join(f"  📥 {name}" for name in lobby_names)

        self._send_response(
            f"🔗 Control room configured!\n\n"
            f"Paired with {len(lobby_names)} lobby(s):\n"
            f"{lobby_list}\n\n"
            f"Users who join any lobby can DM the bot.\n"
            f"Their messages will appear here for you to reply to.",
            group_id, sender_number,
        )

    def _handle_unpair(self, args: str, group_id: Optional[str], sender_uuid: str,
                       sender_number: str, is_admin: bool, **kwargs):
        """Handle /unpair command - remove room pairing."""
        if not group_id:
            self._send_response("ℹ️ This command must be used in a group.", None, sender_number)
            return

        if not is_admin:
            self._send_response("🔒 Only group admins can unpair rooms.", group_id, sender_number)
            return

        # Check if this room is part of any pair
        pair = self.db.get_room_pair_by_lobby(group_id) or self.db.get_room_pair_by_control(group_id)
        if not pair:
            self._send_response("ℹ️ This room is not part of any pairing.", group_id, sender_number)
            return

        self.db.delete_room_pair(pair.id)
        self._send_response("✂️ Room pairing removed.", group_id, sender_number)

    def _handle_status(self, args: str, group_id: Optional[str], sender_uuid: str,
                       sender_number: str, **kwargs):
        """Handle /status command - show room role and pairing info."""
        if not group_id:
            self._send_response(
                "📊 Informinator is running.\nUse /status in a group to see room configuration.",
                None, sender_number,
            )
            return

        # Check lobby
        pair = self.db.get_room_pair_by_lobby(group_id)
        if pair:
            if pair.control_group_id == "__pending__":
                self._send_response(
                    "📊 Status\n\n"
                    "📥 Lobby (pending)\n\n"
                    "Run @Informinator /setup control in your\n"
                    "control room to complete pairing.",
                    group_id, sender_number,
                )
                return

            sessions = self.db.get_active_sessions_for_pair(pair.id)
            anon = "🔒 Anonymous On" if pair.anonymous_mode else "🔓 Anonymous Off"
            self._send_response(
                f"📊 Status\n\n"
                f"📥 Lobby Online\n"
                f"📡 Control Room Online\n"
                f"{anon}\n"
                f"👥 {len(sessions)} active sessions",
                group_id, sender_number,
            )
            return

        # Check control
        pair = self.db.get_room_pair_by_control(group_id)
        if pair:
            # Get all lobbies paired with this control room
            all_pairs = self.db.get_all_room_pairs()
            control_pairs = [p for p in all_pairs if p.control_group_id == group_id]

            lobby_lines = []
            total_sessions = 0
            for cp in control_pairs:
                lobby_group = self.db.get_group_by_id(cp.lobby_group_id)
                sessions = self.db.get_active_sessions_for_pair(cp.id)
                total_sessions += len(sessions)
                lobby_name = lobby_group.name if lobby_group else cp.lobby_group_id[:12]
                lobby_lines.append(f"📥 Lobby: {lobby_name}")

            anon = "🔒 Anonymous On" if pair.anonymous_mode else "🔓 Anonymous Off"
            lobby_list = "\n".join(lobby_lines) if lobby_lines else "📥 No lobbies"
            self._send_response(
                f"📊 Status\n\n"
                f"📡 Control Room Online\n"
                f"{lobby_list}\n"
                f"{anon}\n"
                f"👥 {total_sessions} active sessions",
                group_id, sender_number,
            )
            return

        self._send_response(
            "ℹ️ This room is not configured.\nUse /setup lobby or /setup control.",
            group_id, sender_number,
        )

    def _handle_anonymous(self, args: str, group_id: Optional[str], sender_uuid: str,
                          sender_number: str, is_admin: bool, **kwargs):
        """Handle /anonymous on|off command."""
        if not group_id:
            self._send_response("ℹ️ This command must be used in a group.", None, sender_number)
            return

        if not is_admin:
            self._send_response("🔒 Only group admins can change anonymous mode.", group_id, sender_number)
            return

        # Determine if run from lobby (single pair) or control room (all pairs)
        lobby_pair = self.db.get_room_pair_by_lobby(group_id)
        if lobby_pair:
            pairs = [lobby_pair]
        else:
            # From control room — apply to all lobbies paired with this control room
            all_pairs = self.db.get_all_room_pairs()
            pairs = [p for p in all_pairs if p.control_group_id == group_id]

        if not pairs:
            self._send_response("ℹ️ This room is not configured yet.", group_id, sender_number)
            return

        mode = args.strip().lower()
        if mode == "on":
            for pair in pairs:
                self.db.update_room_pair(pair.id, anonymous_mode=True)
            if len(pairs) > 1:
                self._send_response(
                    f"🔒 Anonymous mode enabled for all {len(pairs)} lobbies.\n"
                    "Users will appear as pseudonyms (User A, User B, etc.)",
                    group_id, sender_number,
                )
            else:
                self._send_response(
                    "🔒 Anonymous mode enabled.\n"
                    "Users will appear as pseudonyms (User A, User B, etc.)",
                    group_id, sender_number,
                )
        elif mode == "off":
            for pair in pairs:
                self.db.update_room_pair(pair.id, anonymous_mode=False)
            if len(pairs) > 1:
                self._send_response(
                    f"🔓 Anonymous mode disabled for all {len(pairs)} lobbies.\n"
                    "User names/numbers will be visible.",
                    group_id, sender_number,
                )
            else:
                self._send_response(
                    "🔓 Anonymous mode disabled.\n"
                    "User names/numbers will be visible.",
                    group_id, sender_number,
                )
        else:
            current = "🔒 On" if pairs[0].anonymous_mode else "🔓 Off"
            self._send_response(
                f"ℹ️ Anonymous mode: {current}\n"
                f"Usage: /anonymous on|off",
                group_id, sender_number,
            )

    def _handle_greeting(self, args: str, group_id: Optional[str], sender_uuid: str,
                         sender_number: str, is_admin: bool, **kwargs):
        """Handle /greeting [lobby name: message] command."""
        if not group_id:
            self._send_response("ℹ️ This command must be used in a group.", None, sender_number)
            return

        if not is_admin:
            self._send_response("🔒 Only group admins can change the greeting.", group_id, sender_number)
            return

        # From a lobby — simple single-pair behavior
        lobby_pair = self.db.get_room_pair_by_lobby(group_id)
        if lobby_pair:
            if not args.strip():
                self._send_response(
                    f"💬 Current greeting:\n\n{lobby_pair.greeting_message}\n\n"
                    f"To change: /greeting Your new message here",
                    group_id, sender_number,
                )
                return
            self.db.update_room_pair(lobby_pair.id, greeting_message=args.strip())
            self._send_response("✅ Greeting updated!", group_id, sender_number)
            return

        # From control room — get all paired lobbies
        all_pairs = self.db.get_all_room_pairs()
        control_pairs = [p for p in all_pairs if p.control_group_id == group_id]

        if not control_pairs:
            self._send_response("ℹ️ This room is not configured yet.", group_id, sender_number)
            return

        # Single lobby — simple behavior
        if len(control_pairs) == 1:
            pair = control_pairs[0]
            if not args.strip():
                self._send_response(
                    f"💬 Current greeting:\n\n{pair.greeting_message}\n\n"
                    f"To change: /greeting Your new message here",
                    group_id, sender_number,
                )
                return
            self.db.update_room_pair(pair.id, greeting_message=args.strip())
            self._send_response("✅ Greeting updated!", group_id, sender_number)
            return

        # Multiple lobbies — require lobby name prefix
        if not args.strip():
            # Show all greetings
            lines = []
            for pair in control_pairs:
                lobby_group = self.db.get_group_by_id(pair.lobby_group_id)
                lobby_name = lobby_group.name if lobby_group else pair.lobby_group_id[:12]
                greeting = pair.greeting_message or "(no greeting set)"
                lines.append(f"📥 {lobby_name}:\n{greeting}")
            greeting_list = "\n\n".join(lines)
            self._send_response(
                f"💬 Current greetings:\n\n{greeting_list}\n\n"
                f"To change: /greeting <lobby name>: Your new message",
                group_id, sender_number,
            )
            return

        # Parse "lobby name: message" format
        if ":" not in args:
            lobby_names = []
            for pair in control_pairs:
                lobby_group = self.db.get_group_by_id(pair.lobby_group_id)
                lobby_names.append(lobby_group.name if lobby_group else pair.lobby_group_id[:12])
            name_list = "\n".join(f"  - {name}" for name in lobby_names)
            self._send_response(
                f"ℹ️ Multiple lobbies configured. Specify which lobby:\n"
                f"/greeting <lobby name>: Your message\n\nAvailable lobbies:\n{name_list}",
                group_id, sender_number,
            )
            return

        lobby_prefix, new_greeting = args.split(":", 1)
        lobby_prefix = lobby_prefix.strip()
        new_greeting = new_greeting.strip()

        if not new_greeting:
            self._send_response("ℹ️ Please provide a greeting message after the colon.", group_id, sender_number)
            return

        # Match lobby by name prefix
        target_pair = None
        for pair in control_pairs:
            lobby_group = self.db.get_group_by_id(pair.lobby_group_id)
            if lobby_group and lobby_group.name.lower().startswith(lobby_prefix.lower()):
                target_pair = pair
                break

        if not target_pair:
            lobby_names = []
            for pair in control_pairs:
                lobby_group = self.db.get_group_by_id(pair.lobby_group_id)
                lobby_names.append(lobby_group.name if lobby_group else pair.lobby_group_id[:12])
            name_list = "\n".join(f"  - {name}" for name in lobby_names)
            self._send_response(
                f"⚠️ No lobby matching \"{lobby_prefix}\".\n\nAvailable lobbies:\n{name_list}",
                group_id, sender_number,
            )
            return

        self.db.update_room_pair(target_pair.id, greeting_message=new_greeting)
        lobby_group = self.db.get_group_by_id(target_pair.lobby_group_id)
        lobby_name = lobby_group.name if lobby_group else target_pair.lobby_group_id[:12]
        self._send_response(f"✅ Greeting updated for {lobby_name}!", group_id, sender_number)

    def _handle_dm(self, args: str, group_id: Optional[str], sender_uuid: str,
                   sender_number: str, **kwargs):
        """Handle /dm command - bot initiates DM with the user."""
        if not group_id:
            self._send_response("💬 You're already in a DM with me!", None, sender_number)
            return

        # Must be in a lobby
        pair = self.db.get_room_pair_by_lobby(group_id)
        if not pair:
            self._send_response("ℹ️ This command is only available in lobby rooms.", group_id, sender_number)
            return

        # Use phone number if available, otherwise UUID
        recipient = sender_number or sender_uuid
        success = self.relay.handle_dm_request(group_id, sender_uuid, recipient)
        if not success:
            self._send_response("⚠️ Failed to send DM. Try messaging me directly.", group_id, sender_number)

    def _handle_rejoin(self, args: str, group_id: Optional[str], sender_uuid: str,
                       sender_number: str, is_admin: bool, **kwargs):
        """Handle /rejoin [lobby name] command - re-add admin to lobby."""
        if not group_id:
            self._send_response("ℹ️ This command must be used in the control room.", None, sender_number)
            return

        if not is_admin:
            self._send_response("🔒 Only admins can use /rejoin.", group_id, sender_number)
            return

        # Get all lobbies paired with this control room
        all_pairs = self.db.get_all_room_pairs()
        control_pairs = [p for p in all_pairs if p.control_group_id == group_id]

        if not control_pairs:
            self._send_response("ℹ️ This room is not configured as a control room.", group_id, sender_number)
            return

        lobby_name_arg = args.strip()

        if lobby_name_arg and len(control_pairs) > 1:
            # Match lobby by name
            target_pair = None
            for pair in control_pairs:
                lobby_group = self.db.get_group_by_id(pair.lobby_group_id)
                if lobby_group and lobby_group.name.lower().startswith(lobby_name_arg.lower()):
                    target_pair = pair
                    break

            if not target_pair:
                lobby_names = []
                for pair in control_pairs:
                    lobby_group = self.db.get_group_by_id(pair.lobby_group_id)
                    lobby_names.append(lobby_group.name if lobby_group else pair.lobby_group_id[:12])
                name_list = "\n".join(f"  - {name}" for name in lobby_names)
                self._send_response(
                    f"⚠️ No lobby matching \"{lobby_name_arg}\".\n\nAvailable lobbies:\n{name_list}",
                    group_id, sender_number,
                )
                return

            pairs_to_rejoin = [target_pair]
        elif len(control_pairs) == 1:
            pairs_to_rejoin = control_pairs
        else:
            # Multiple lobbies, no arg specified — rejoin all
            pairs_to_rejoin = control_pairs

        # Try to add the admin to each lobby and make them admin
        recipient = sender_number or sender_uuid
        succeeded = []
        failed = []
        for pair in pairs_to_rejoin:
            lobby_group = self.db.get_group_by_id(pair.lobby_group_id)
            lobby_name = lobby_group.name if lobby_group else pair.lobby_group_id[:12]
            success = self.signal.invite_to_group(pair.lobby_group_id, recipient)
            if success:
                self.signal.set_group_admin(pair.lobby_group_id, recipient)
                succeeded.append(lobby_name)
            else:
                failed.append(lobby_name)

        if succeeded and not failed:
            if len(succeeded) == 1:
                self._send_response(f"👋 You've been re-added to {succeeded[0]} as admin.", group_id, sender_number)
            else:
                name_list = ", ".join(succeeded)
                self._send_response(f"👋 You've been re-added to {len(succeeded)} lobbies as admin: {name_list}", group_id, sender_number)
        elif failed:
            msg = f"⚠️ Failed to rejoin: {', '.join(failed)}"
            if succeeded:
                msg = f"👋 Rejoined: {', '.join(succeeded)}\n{msg}"
            self._send_response(msg, group_id, sender_number)

    def _handle_help(self, args: str, group_id: Optional[str], sender_uuid: str,
                     sender_number: str, **kwargs):
        """Handle /help command."""
        help_text = (
            "📋 Informinator Commands\n"
            "\n"
            "⚙️ Setup\n"
            "  /setup lobby — Mark room as lobby\n"
            "  /setup control — Mark room as control\n"
            "  /unpair — Remove room pairing\n"
            "\n"
            "🔧 Configuration\n"
            "  /anonymous on|off — Toggle pseudonyms\n"
            "  /greeting <msg> — Set lobby greeting\n"
            "\n"
            "💬 Messaging\n"
            "  /dm — Request a private DM\n"
            "  /rejoin — Re-add yourself to lobby\n"
            "\n"
            "📊 Info\n"
            "  /status — Show room config\n"
            "  /help — This message\n"
            "\n"
            "🔒 Admin commands require group admin permissions."
        )

        self._send_response(help_text, group_id, sender_number)
