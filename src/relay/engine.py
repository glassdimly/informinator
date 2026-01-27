"""Core relay engine for Informinator.

Handles the message relay flow between lobby users and control room operators.
"""

import logging
import os
from typing import List, Optional

from ..database.repository import DatabaseRepository
from ..database.models import ActiveSession, RoomPair
from .session_manager import SessionManager
from .attachments import get_attachment_paths, format_attachment_info

logger = logging.getLogger(__name__)


class RelayEngine:
    """Core message relay logic between lobby and control rooms."""

    def __init__(self, signal_client, db: DatabaseRepository, session_manager: SessionManager):
        """Initialize relay engine.

        Args:
            signal_client: SignalSSEClient instance for sending messages
            db: Database repository
            session_manager: Session lifecycle manager
        """
        self.signal = signal_client
        self.db = db
        self.sessions = session_manager

    def handle_dm(
        self,
        sender_uuid: str,
        sender_number: str,
        message_text: Optional[str],
        timestamp: int,
        sender_name: Optional[str] = None,
        attachments: Optional[List[dict]] = None,
    ) -> bool:
        """Handle an incoming DM to the bot.

        Supports two modes:
        1. Lobby user DM - user has an active session from joining a lobby
        2. Direct DM - user messages bot without joining a lobby

        Args:
            sender_uuid: UUID of the DM sender
            sender_number: Phone number or UUID of the DM sender
            message_text: Text content of the message
            timestamp: Signal timestamp of the message
            sender_name: Profile name of the DM sender
            attachments: List of attachment metadata dicts

        Returns:
            True if message was forwarded successfully
        """
        # Find user's active session (lobby or direct DM)
        session = self.sessions.get_session_for_user(sender_uuid)

        if session:
            # Update session with info from DM event if missing
            updates = {}
            if sender_number and sender_number.startswith("+") and not session.user_number:
                updates["user_number"] = sender_number
            if sender_name and not session.user_name:
                updates["user_name"] = sender_name
            if updates:
                self.db.update_session(session.id, **updates)
                for key, val in updates.items():
                    setattr(session, key, val)
                logger.info(f"Updated session {session.id} with DM info: {list(updates.keys())}")

            # Route based on session type
            if session.is_direct_dm:
                return self.forward_direct_dm_to_control(
                    session=session,
                    message_text=message_text,
                    timestamp=timestamp,
                    attachments=attachments,
                    sender_number=sender_number,
                )
            else:
                room_pair = self.db.get_room_pair_by_id(session.room_pair_id)
                if not room_pair:
                    logger.error(f"Room pair {session.room_pair_id} not found for session {session.id}")
                    return False
                return self.forward_dm_to_control(
                    session=session,
                    room_pair=room_pair,
                    message_text=message_text,
                    timestamp=timestamp,
                    attachments=attachments,
                    sender_number=sender_number,
                )

        # No existing session - handle as direct DM
        return self.handle_direct_dm(
            sender_uuid=sender_uuid,
            sender_number=sender_number,
            sender_name=sender_name,
            message_text=message_text,
            timestamp=timestamp,
            attachments=attachments,
        )

    def forward_dm_to_control(
        self,
        session: ActiveSession,
        room_pair: RoomPair,
        message_text: Optional[str],
        timestamp: int,
        attachments: Optional[List[dict]] = None,
        sender_number: Optional[str] = None,
    ) -> bool:
        """Forward a lobby user's DM to the paired control room.

        Args:
            session: The user's active session
            room_pair: The room pair configuration
            message_text: Text content
            timestamp: Original message timestamp
            attachments: Attachment metadata
            sender_number: Sender's phone number (for DM replies)

        Returns:
            True if forwarded successfully
        """
        display_name = self.sessions.get_display_name(session, room_pair)

        # Get lobby name for label
        lobby_group = self.db.get_group_by_id(room_pair.lobby_group_id)
        lobby_name = lobby_group.name if lobby_group else "Lobby"

        # Build forwarded message with lobby name label
        parts = [f"📥 [{lobby_name}] {display_name}:"]
        if message_text:
            parts.append(message_text)

        # Add attachment info if present
        att_info = format_attachment_info(attachments) if attachments else None
        if att_info:
            parts.append(att_info)

        forwarded_text = "\n".join(parts) if len(parts) > 1 else parts[0]

        # Send to control room (with attachments if available)
        attachment_paths = []
        if attachments:
            attachment_paths = get_attachment_paths(attachments)

        if attachment_paths:
            sent_timestamp = self.signal.send_message_with_attachments(
                message=forwarded_text,
                group_id=room_pair.control_group_id,
                attachment_paths=attachment_paths,
            )
        else:
            sent_timestamp = self.signal.send_message(
                message=forwarded_text,
                group_id=room_pair.control_group_id,
            )

        if sent_timestamp:
            # Store relay mapping using the forwarded message's timestamp
            # so quote-replies in the control room can be matched back
            self.db.create_relay_mapping(
                session_id=session.id,
                forwarded_message_timestamp=sent_timestamp,
                original_sender_uuid=session.user_uuid,
                direction="to_control",
            )
            # React to the user's DM to confirm it was forwarded
            self.signal.send_reaction(
                "✅", session.user_uuid, timestamp,
                recipient=sender_number,
            )
            logger.info(f"Forwarded DM to control room (ts={sent_timestamp})")

        return bool(sent_timestamp)

    def handle_direct_dm(
        self,
        sender_uuid: str,
        sender_number: str,
        sender_name: Optional[str],
        message_text: Optional[str],
        timestamp: int,
        attachments: Optional[List[dict]] = None,
    ) -> bool:
        """Handle a direct DM from a user who hasn't joined a lobby.

        Creates a virtual session and forwards to the control room.

        Args:
            sender_uuid: UUID of the DM sender
            sender_number: Phone number of the DM sender
            sender_name: Profile name of the DM sender
            message_text: Text content
            timestamp: Original message timestamp
            attachments: Attachment metadata

        Returns:
            True if message was forwarded successfully
        """
        # Check if we have a control room configured
        control_pair = self.db.get_active_control_room()
        if not control_pair:
            self.signal.send_message(
                "The bot is not fully configured yet. Please try again later.",
                recipient=sender_number,
            )
            return False

        # Create or get direct DM session
        session, is_new = self.sessions.get_or_create_direct_dm_session(
            user_uuid=sender_uuid,
            user_name=sender_name,
            user_number=sender_number,
        )

        # Send greeting on first contact
        if is_new:
            greeting = self._get_direct_dm_greeting()
            self.signal.send_message(greeting, recipient=sender_number)

        # Forward to control room
        return self.forward_direct_dm_to_control(
            session=session,
            message_text=message_text,
            timestamp=timestamp,
            attachments=attachments,
            sender_number=sender_number,
        )

    def forward_direct_dm_to_control(
        self,
        session: ActiveSession,
        message_text: Optional[str],
        timestamp: int,
        attachments: Optional[List[dict]] = None,
        sender_number: Optional[str] = None,
    ) -> bool:
        """Forward a direct DM to the control room.

        Uses distinct labeling with [Direct] prefix instead of lobby name.

        Args:
            session: The direct DM user's session
            message_text: Text content
            timestamp: Original message timestamp
            attachments: Attachment metadata
            sender_number: Sender's phone number

        Returns:
            True if forwarded successfully
        """
        control_pair = self.db.get_active_control_room()
        if not control_pair:
            return False

        display_name = self.sessions.get_display_name(session, room_pair=None)

        # Build forwarded message with [Direct] label
        parts = [f"💬 [Direct] {display_name}:"]
        if message_text:
            parts.append(message_text)

        att_info = format_attachment_info(attachments) if attachments else None
        if att_info:
            parts.append(att_info)

        forwarded_text = "\n".join(parts) if len(parts) > 1 else parts[0]

        # Send to control room
        attachment_paths = get_attachment_paths(attachments) if attachments else []

        if attachment_paths:
            sent_timestamp = self.signal.send_message_with_attachments(
                message=forwarded_text,
                group_id=control_pair.control_group_id,
                attachment_paths=attachment_paths,
            )
        else:
            sent_timestamp = self.signal.send_message(
                message=forwarded_text,
                group_id=control_pair.control_group_id,
            )

        if sent_timestamp:
            self.db.create_relay_mapping(
                session_id=session.id,
                forwarded_message_timestamp=sent_timestamp,
                original_sender_uuid=session.user_uuid,
                direction="to_control",
            )
            self.signal.send_reaction(
                "✅", session.user_uuid, timestamp,
                recipient=sender_number,
            )
            logger.info(f"Forwarded direct DM to control room (ts={sent_timestamp})")

        return bool(sent_timestamp)

    def _get_direct_dm_greeting(self) -> str:
        """Get the greeting message for direct DM users."""
        return os.getenv(
            "DIRECT_DM_GREETING",
            "Hello! Your message has been forwarded to our team. "
            "They will reply to you through me."
        )

    def handle_reply_in_control(
        self,
        control_group_id: str,
        reply_text: str,
        quoted_timestamp: int,
        sender_uuid: str,
        timestamp: int = 0,
        attachments: Optional[List[dict]] = None,
    ) -> bool:
        """Handle a reply in the control room to a forwarded message.

        Looks up the relay mapping and sends the reply back to the original user.

        Args:
            control_group_id: Group ID of the control room
            reply_text: Text of the reply
            quoted_timestamp: Timestamp of the quoted (forwarded) message
            sender_uuid: UUID of the control room operator replying
            timestamp: Timestamp of the reply message (for reactions)
            attachments: Attachment metadata

        Returns:
            True if reply was sent successfully
        """
        # Look up the relay mapping
        logger.debug(f"Looking up relay mapping for quoted_timestamp={quoted_timestamp}")
        mapping = self.db.get_relay_mapping_by_timestamp(quoted_timestamp)
        if not mapping:
            logger.debug(f"No relay mapping found for ts={quoted_timestamp}, checking join notifications")
            # Check if it's a reply to a join notification
            return self.handle_join_reply(
                control_group_id, reply_text, quoted_timestamp,
                sender_uuid=sender_uuid, timestamp=timestamp,
                attachments=attachments,
            )

        # Get the session to find the user's contact info
        session = mapping.session
        if not session:
            logger.warning(f"No session found for relay mapping {mapping.id}")
            return False

        recipient = session.user_number or session.user_uuid
        if not recipient:
            logger.warning(f"No identifier for session {session.id}")
            return False

        # Send reply to the original user via DM
        attachment_paths = get_attachment_paths(attachments) if attachments else []
        if attachment_paths:
            success = self.signal.send_message_with_attachments(
                message=reply_text,
                recipient=recipient,
                attachment_paths=attachment_paths,
            )
        else:
            success = self.signal.send_message(
                message=reply_text,
                recipient=recipient,
            )

        if success:
            # React to the operator's message to confirm delivery
            if timestamp:
                self.signal.send_reaction(
                    "✅", sender_uuid, timestamp,
                    group_id=control_group_id,
                )
            logger.info(f"Relayed reply to user {session.user_uuid[:8]}")

        return success

    def handle_member_joined(
        self,
        group_id: str,
        user_uuid: str,
        user_name: Optional[str] = None,
        user_number: Optional[str] = None,
    ) -> bool:
        """Handle a new member joining a lobby room.

        Sends a greeting in the lobby and notifies the control room.

        Args:
            group_id: Group ID where the join happened
            user_uuid: UUID of the new member
            user_name: Display name of the new member
            user_number: Phone number of the new member

        Returns:
            True if handled successfully
        """
        room_pair = self.db.get_room_pair_by_lobby(group_id)
        if not room_pair:
            return False  # Not a lobby room

        # Skip if it's the bot itself
        bot_uuid = self.signal.get_own_uuid()
        if user_uuid == bot_uuid:
            return False

        # Look up contact info if we don't have a name
        if not user_name:
            contact_info = self.signal.get_contact_info(user_uuid)
            if contact_info:
                user_name = user_name or contact_info.get("name")
                user_number = user_number or contact_info.get("number")

        # Create or get existing session
        session, is_new = self.sessions.handle_member_join(
            room_pair=room_pair,
            user_uuid=user_uuid,
            user_name=user_name,
            user_number=user_number,
        )

        # Only send greeting and notification for new sessions
        if not is_new:
            return True  # Session already existed, no notification needed

        # Send greeting in lobby
        greeting_result = self.signal.send_message(
            message=room_pair.greeting_message,
            group_id=group_id,
        )
        if not greeting_result:
            logger.warning(f"Failed to send greeting to lobby {group_id}")

        # Notify control room
        display_name = self.sessions.get_display_name(session, room_pair)
        lobby_group = self.db.get_group_by_id(group_id)
        lobby_name = lobby_group.name if lobby_group else "the lobby"
        notification = f"👋 {display_name} joined {lobby_name}.\n↩️ Reply to this message to reach them."

        notification_timestamp = self.signal.send_message(
            message=notification,
            group_id=room_pair.control_group_id,
        )

        # Store the join notification timestamp for reply-to-initiate
        if notification_timestamp:
            self.db.update_session(
                session.id,
                join_notification_timestamp=notification_timestamp,
            )
        else:
            logger.warning(f"Failed to send join notification to control room for pair {room_pair.id}")

        logger.info(f"Member joined lobby (pair={room_pair.id})")
        return bool(notification_timestamp)

    def handle_member_left(self, group_id: str, user_uuid: str) -> bool:
        """Handle a member leaving a lobby room.

        Notifies the control room and ends the session.

        Args:
            group_id: Group ID where the leave happened
            user_uuid: UUID of the departing member

        Returns:
            True if handled successfully
        """
        room_pair = self.db.get_room_pair_by_lobby(group_id)
        if not room_pair:
            return False

        # Get session before ending it (to get display name)
        session = self.db.get_active_session(room_pair.id, user_uuid)
        if not session:
            return False

        display_name = self.sessions.get_display_name(session, room_pair)
        lobby_group = self.db.get_group_by_id(group_id)
        lobby_name = lobby_group.name if lobby_group else "the lobby"

        # End the session
        self.sessions.handle_member_leave(room_pair, user_uuid)

        # Notify control room
        notification = f"🚪 {display_name} left {lobby_name}."
        result = self.signal.send_message(
            message=notification,
            group_id=room_pair.control_group_id,
        )
        if not result:
            logger.warning(f"Failed to send leave notification to control room for pair {room_pair.id}")

        logger.info(f"Member left lobby (pair={room_pair.id})")
        return True

    def handle_join_reply(
        self,
        control_group_id: str,
        reply_text: str,
        quoted_timestamp: int,
        sender_uuid: str = "",
        timestamp: int = 0,
        attachments: Optional[List[dict]] = None,
    ) -> bool:
        """Handle a control room reply to a join notification.

        This initiates a DM conversation with the lobby user.

        Args:
            control_group_id: Control room group ID
            reply_text: Text of the reply
            quoted_timestamp: Timestamp of the join notification being replied to
            sender_uuid: UUID of the control room operator replying
            timestamp: Timestamp of the reply message (for reactions)
            attachments: Attachment metadata

        Returns:
            True if DM was initiated successfully
        """
        # Find the session that has this join notification timestamp
        room_pair = self.db.get_room_pair_by_control(control_group_id)
        if not room_pair:
            return False

        # Look through active sessions for one with matching join notification
        sessions = self.db.get_active_sessions_for_pair(room_pair.id)
        target_session = None
        for session in sessions:
            if session.join_notification_timestamp == quoted_timestamp:
                target_session = session
                break

        if not target_session:
            logger.debug(f"No session found with join notification ts={quoted_timestamp}")
            return False

        recipient = target_session.user_number or target_session.user_uuid
        if not recipient:
            logger.warning(f"No identifier for session {target_session.id}")
            return False

        # Send DM to the lobby user
        attachment_paths = get_attachment_paths(attachments) if attachments else []
        if attachment_paths:
            success = self.signal.send_message_with_attachments(
                message=reply_text,
                recipient=recipient,
                attachment_paths=attachment_paths,
            )
        else:
            success = self.signal.send_message(
                message=reply_text,
                recipient=recipient,
            )

        if success:
            # React to the operator's message to confirm delivery
            if timestamp and sender_uuid:
                self.signal.send_reaction(
                    "✅", sender_uuid, timestamp,
                    group_id=control_group_id,
                )
            logger.info(f"Initiated DM with user {target_session.user_uuid[:8]} from control room")

        return success

    def handle_dm_request(self, group_id: str, user_uuid: str, user_number: str) -> bool:
        """Handle @Informinator /dm command in lobby.

        Bot sends a DM to the user to initiate private conversation.

        Args:
            group_id: Lobby group ID
            user_uuid: User's UUID
            user_number: User's phone number

        Returns:
            True if DM was sent successfully
        """
        room_pair = self.db.get_room_pair_by_lobby(group_id)
        if not room_pair:
            return False

        return self.signal.send_message(
            message="💬 Private channel open.\n"
            "↩️ Reply here and I'll relay your message to the team.",
            recipient=user_number,
        )
