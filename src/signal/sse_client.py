"""SSE streaming client for signal-cli daemon.

This module provides real-time message reception via Server-Sent Events (SSE)
and JSON-RPC for sending messages/reactions for the Informinator relay bot.
"""

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, Any, List, Optional, Generator
import requests
import sseclient

logger = logging.getLogger(__name__)


@dataclass
class SignalMessage:
    """Received Signal message."""
    timestamp: int
    source_uuid: str
    source_number: Optional[str]
    source_name: Optional[str] = None  # Profile name of sender
    group_id: Optional[str] = None
    group_name: Optional[str] = None
    message: Optional[str] = None
    expires_in_seconds: int = 0
    mentions: List[Dict[str, Any]] = field(default_factory=list)  # @mentions in message
    quote: Optional[Dict[str, Any]] = None  # Quoted/replied-to message info
    attachments: List[Dict[str, Any]] = field(default_factory=list)  # Attachment metadata
    group_update: Optional[Dict[str, Any]] = None  # Membership change events
    raw_envelope: Dict[str, Any] = field(default_factory=dict)


def is_bot_mentioned(mentions: List[Dict[str, Any]], bot_uuid: Optional[str]) -> bool:
    """Check if the bot is @mentioned in a message.

    Args:
        mentions: List of mention dicts with 'uuid', 'start', 'length'
        bot_uuid: The bot's UUID (PNI) to check for

    Returns:
        True if bot is mentioned
    """
    if not bot_uuid or not mentions:
        return False
    for mention in mentions:
        if mention.get("uuid") == bot_uuid:
            return True
    return False


def extract_text_after_mentions(message: str, mentions: List[Dict[str, Any]]) -> str:
    """Extract message text with @mention placeholders removed.

    Signal replaces @mentions with a placeholder character (U+FFFC).
    This function removes those placeholders and returns clean text.

    Args:
        message: The original message text
        mentions: List of mention dicts

    Returns:
        Message text with mention placeholders removed and trimmed
    """
    if not message:
        return ""
    # Signal uses U+FFFC (Object Replacement Character) as placeholder for mentions
    # Remove it and clean up whitespace
    cleaned = message.replace('\ufffc', '').strip()
    return cleaned


class SignalSSEClient:
    """Client for signal-cli daemon with SSE streaming.

    Two communication channels:
    - SSE (GET /api/v1/events) - Real-time message reception
    - JSON-RPC (POST /api/v1/rpc) - Sending messages, reactions
    """

    def __init__(self, phone_number: str, host: str = "localhost", port: int = 8080):
        """Initialize SSE client.

        Args:
            phone_number: The registered Signal phone number
            host: Hostname where signal-cli daemon is running
            port: Port number (default 8080 for HTTP API)
        """
        self.phone_number = phone_number
        self.host = host
        self.port = port
        self.base_url = f"http://{host}:{port}/api/v1/rpc"
        self._handlers: List[Callable[[SignalMessage], None]] = []
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._request_id = 0
        self._rpc_lock = threading.Lock()
        self._own_uuid: Optional[str] = None  # Cached bot UUID (PNI)

    # =========================================================================
    # JSON-RPC methods (for sending messages, reactions, etc.)
    # =========================================================================

    def _call_rpc(self, method: str, params: dict = None) -> Any:
        """Make JSON-RPC 2.0 call to signal-cli daemon.

        Args:
            method: RPC method name
            params: Method parameters

        Returns:
            Result from the RPC call

        Raises:
            Exception: If RPC call fails
        """
        with self._rpc_lock:
            self._request_id += 1
            request_id = self._request_id
        payload = {
            "jsonrpc": "2.0",
            "method": method,
            "id": request_id
        }
        if params:
            payload["params"] = params

        response = requests.post(self.base_url, json=payload, timeout=30)
        response.raise_for_status()
        result = response.json()

        if "error" in result:
            error = result["error"]
            raise Exception(f"RPC error {error.get('code')}: {error.get('message')}")
        return result.get("result")

    def is_daemon_running(self) -> bool:
        """Check if signal-cli daemon is accessible."""
        try:
            self._call_rpc("listGroups", {"account": self.phone_number})
            return True
        except Exception as e:
            logger.debug(f"Daemon not accessible: {e}")
            return False

    def send_message(self, message: str, group_id: str = None, recipient: str = None) -> Optional[int]:
        """Send a message via JSON-RPC.

        Args:
            message: Message text
            group_id: Group ID to send to (for group messages)
            recipient: Phone number to send to (for direct messages)

        Returns:
            The sent message timestamp on success, None on failure.
            Can be used as boolean (truthy on success, falsy on failure).
        """
        try:
            params = {"account": self.phone_number, "message": message}
            if group_id:
                params["groupId"] = group_id
            elif recipient:
                params["recipient"] = [recipient]
            else:
                raise ValueError("Must specify either group_id or recipient")
            result = self._call_rpc("send", params)
            logger.debug(f"Message sent to {'group' if group_id else 'DM'}")
            # signal-cli returns {"timestamp": <int>} on success
            if isinstance(result, dict):
                return result.get("timestamp", 1)
            return 1  # Truthy fallback if response format is unexpected
        except Exception as e:
            logger.error(f"Failed to send message: {e}")
            return None

    def send_reaction(self, emoji: str, target_author: str, target_timestamp: int,
                      group_id: str = None, recipient: str = None) -> bool:
        """Send a reaction emoji via JSON-RPC.

        Args:
            emoji: The emoji to react with
            target_author: Phone number of the message author
            target_timestamp: Timestamp of the message to react to
            group_id: Group ID if reacting in a group
            recipient: Recipient phone number if reacting in a DM

        Returns:
            True if successful
        """
        try:
            params = {
                "account": self.phone_number,
                "emoji": emoji,
                "targetAuthor": target_author,
                "targetTimestamp": target_timestamp,
            }
            if group_id:
                params["groupId"] = group_id
            elif recipient:
                params["recipient"] = recipient
            self._call_rpc("sendReaction", params)
            logger.debug(f"Reaction {emoji} sent to message {target_timestamp}")
            return True
        except Exception as e:
            logger.warning(f"Failed to send reaction: {e}")
            return False

    def send_message_with_attachments(
        self, message: str, attachment_paths: List[str],
        group_id: str = None, recipient: str = None
    ) -> Optional[int]:
        """Send a message with attachments via JSON-RPC.

        Args:
            message: Message text
            attachment_paths: List of local file paths to attach
            group_id: Group ID to send to (for group messages)
            recipient: Phone number to send to (for direct messages)

        Returns:
            The sent message timestamp on success, None on failure.
        """
        try:
            params = {
                "account": self.phone_number,
                "message": message,
                "attachments": attachment_paths,
            }
            if group_id:
                params["groupId"] = group_id
            elif recipient:
                params["recipient"] = [recipient]
            else:
                raise ValueError("Must specify either group_id or recipient")
            result = self._call_rpc("send", params)
            logger.debug(f"Message with {len(attachment_paths)} attachments sent to {'group' if group_id else 'DM'}")
            if isinstance(result, dict):
                return result.get("timestamp", 1)
            return 1
        except Exception as e:
            logger.error(f"Failed to send message with attachments: {e}")
            return None

    def invite_to_group(self, group_id: str, recipient: str) -> bool:
        """Invite a user to a group.

        Args:
            group_id: Group ID to invite to
            recipient: Phone number or UUID of user to invite

        Returns:
            True if successful
        """
        if not recipient:
            logger.error("Cannot invite to group: no recipient specified")
            return False
        try:
            params = {
                "account": self.phone_number,
                "groupId": group_id,
                "member": [recipient],
            }
            self._call_rpc("updateGroup", params)
            logger.info("Invited member to group")
            return True
        except Exception as e:
            logger.error(f"Failed to invite to group: {e}")
            return False

    def set_group_admin(self, group_id: str, member: str) -> bool:
        """Set a member as admin in a group.

        Args:
            group_id: Group ID
            member: Phone number or UUID of the member to promote

        Returns:
            True if successful
        """
        if not member:
            logger.error("Cannot set admin: no member specified")
            return False
        try:
            self._call_rpc("updateGroup", {
                "account": self.phone_number,
                "groupId": group_id,
                "admin": [member],
            })
            logger.info("Set member as admin in group")
            return True
        except Exception as e:
            logger.error(f"Failed to set group admin: {e}")
            return False

    def list_groups(self) -> List[Dict[str, Any]]:
        """List all groups via JSON-RPC."""
        result = self._call_rpc("listGroups", {"account": self.phone_number})
        return result if result else []

    def accept_group_invite(self, group_id: str) -> bool:
        """Accept a pending group invite.

        Args:
            group_id: The group ID to accept invite for

        Returns:
            True if successful
        """
        try:
            self._call_rpc("updateGroup", {
                "account": self.phone_number,
                "groupId": group_id,
            })
            logger.info(f"Accepted group invite for group {group_id[:20]}...")
            return True
        except Exception as e:
            logger.error(f"Failed to accept group invite: {e}")
            return False

    def get_contact_info(self, identifier: str) -> Optional[Dict[str, str]]:
        """Get contact info (name, number) for a user by UUID or phone number.

        Checks multiple sources: listContacts, group memberships, and getUserStatus.

        Args:
            identifier: UUID or phone number of the user

        Returns:
            Dict with 'name' and 'number' keys, or None if not found
        """
        try:
            # First try listContacts
            contacts = self._call_rpc("listContacts", {"account": self.phone_number})
            if contacts:
                for contact in contacts:
                    if contact.get("uuid") == identifier or contact.get("number") == identifier:
                        name = contact.get("profileName") or contact.get("name") or contact.get("givenName")
                        number = contact.get("number")
                        if name:
                            return {"name": name, "number": number}

            # Check group memberships - often has profile names
            groups = self.list_groups()
            for group in groups:
                for member in group.get("members", []):
                    if member.get("uuid") == identifier or member.get("number") == identifier:
                        name = member.get("profileName") or member.get("name")
                        number = member.get("number")
                        if name:
                            return {"name": name, "number": number}

            # Last resort: try getUserStatus (may have profile name)
            result = self._call_rpc("getUserStatus", {"recipient": [identifier]})
            if result and len(result) > 0:
                status = result[0]
                name = status.get("profileName") or status.get("name")
                number = status.get("number")
                if name:
                    return {"name": name, "number": number}

            return None
        except Exception as e:
            logger.debug(f"Failed to get contact info for {identifier[:12] if len(identifier) > 12 else identifier}...: {e}")
            return None

    def get_own_uuid(self) -> Optional[str]:
        """Get the bot's own UUID used in @mentions.

        Returns:
            The bot's UUID or None if not found
        """
        if self._own_uuid:
            return self._own_uuid

        try:
            # First try group membership - this is the UUID used in @mentions
            groups = self.list_groups()
            members_with_numbers = 0
            for group in groups:
                members = group.get("members", [])
                for member in members:
                    member_number = member.get("number")
                    if member_number:
                        members_with_numbers += 1
                    if member_number == self.phone_number:
                        uuid = member.get("uuid")
                        if uuid:
                            self._own_uuid = uuid
                            logger.info(f"Found bot UUID from group membership: {uuid[:12]}...")
                            return uuid

            # Fallback for new bots with no groups: try getUserStatus
            logger.info(f"UUID detection: {len(groups)} groups, {members_with_numbers} members with phone numbers, no match")
            result = self._call_rpc("getUserStatus", {"recipient": [self.phone_number]})
            if result and len(result) > 0:
                uuid = result[0].get("uuid")
                if uuid:
                    self._own_uuid = uuid
                    logger.info(f"Found bot UUID from getUserStatus: {uuid[:12]}...")
                    return uuid

            logger.warning("Could not determine bot's own UUID")
            return None
        except Exception as e:
            logger.error(f"Failed to get bot UUID: {e}")
            return None

    def refresh_uuid_from_group(self, group_id: str) -> Optional[str]:
        """Refresh cached UUID using a specific group's membership.

        Call this after joining a group to get the correct UUID for @mentions.
        """
        try:
            groups = self.list_groups()
            for group in groups:
                if group.get("id") == group_id:
                    for member in group.get("members", []):
                        if member.get("number") == self.phone_number:
                            uuid = member.get("uuid")
                            if uuid and uuid != self._own_uuid:
                                old_uuid = self._own_uuid
                                self._own_uuid = uuid
                                logger.info(f"Updated bot UUID from group: {uuid[:12]}...")
                                return uuid
        except Exception as e:
            logger.debug(f"Failed to refresh UUID from group: {e}")
        return self._own_uuid

    # =========================================================================
    # SSE streaming (for receiving messages in real-time)
    # =========================================================================

    def add_handler(self, handler: Callable[[SignalMessage], None]) -> None:
        """Add a handler for incoming messages.

        Args:
            handler: Function that takes a SignalMessage and processes it
        """
        self._handlers.append(handler)

    def _parse_envelope(self, envelope: dict) -> Optional[SignalMessage]:
        """Parse signal-cli envelope into SignalMessage.

        Args:
            envelope: Raw envelope from signal-cli

        Returns:
            SignalMessage or None if not parseable
        """
        try:
            # Handle both formats: source as UUID string or as dict
            source = envelope.get("source")
            if isinstance(source, dict):
                source_uuid = envelope.get("sourceUuid") or source.get("uuid")
                source_number = envelope.get("sourceNumber") or source.get("number")
                source_name = envelope.get("sourceName") or source.get("name") or source.get("profileName")
            else:
                source_uuid = envelope.get("sourceUuid") or source
                source_number = envelope.get("sourceNumber")
                source_name = envelope.get("sourceName")

            data_message = envelope.get("dataMessage", {})
            group_info = data_message.get("groupInfo", {})

            # Extract @mentions from message
            # Format: [{"uuid": "...", "start": N, "length": N}, ...]
            mentions = data_message.get("mentions", [])

            # Extract quote (reply-to) info
            # Format: {"id": timestamp, "author": "+1234567890", "text": "..."}
            quote = data_message.get("quote")

            # Extract attachments
            # Format: [{"contentType": "image/jpeg", "filename": "...", "id": "...", "size": N}]
            attachments = data_message.get("attachments", [])

            # Extract group membership changes
            # Check for groupV2 update info (members added/removed)
            group_update = None
            if not data_message and envelope.get("dataMessage") is None:
                # Check for typing or receipt messages - skip
                pass
            # Group update can come as a separate field
            sync_message = envelope.get("syncMessage", {})
            if sync_message:
                sent = sync_message.get("sentMessage", {})
                if sent.get("groupInfo"):
                    group_info = sent.get("groupInfo", {})
            # Also check for group update in the data message itself
            group_v2_info = data_message.get("groupInfo", {})
            if group_v2_info.get("type") in ("UPDATE", "MEMBER_ADDED", "MEMBER_REMOVED"):
                group_update = group_v2_info

            return SignalMessage(
                timestamp=envelope.get("timestamp", 0),
                source_uuid=source_uuid,
                source_number=source_number,
                source_name=source_name,
                group_id=group_info.get("groupId"),
                group_name=group_info.get("groupName") or group_info.get("name"),
                message=data_message.get("message"),
                expires_in_seconds=data_message.get("expiresInSeconds", 0),
                mentions=mentions,
                quote=quote,
                attachments=attachments,
                group_update=group_update,
                raw_envelope=envelope
            )
        except Exception as e:
            logger.warning(f"Failed to parse envelope: {e}")
            return None

    def stream_messages(self) -> Generator[SignalMessage, None, None]:
        """Stream messages via SSE.

        Yields:
            SignalMessage objects as they arrive
        """
        sse_url = f"http://{self.host}:{self.port}/api/v1/events"
        logger.info(f"Connecting to SSE stream at {sse_url}")

        response = None
        try:
            response = requests.get(sse_url, stream=True, timeout=(10, None))
            response.raise_for_status()

            client = sseclient.SSEClient(response)
            logger.info("SSE connected, waiting for messages...")

            for event in client.events():
                if not self._running:
                    break
                if event.data:
                    try:
                        # SSE events wrap envelope in outer object
                        # Format: {"envelope": {...}, "account": "+1234567890"}
                        data = json.loads(event.data)
                        envelope = data.get("envelope", data)

                        msg = self._parse_envelope(envelope)
                        if msg:
                            yield msg
                    except json.JSONDecodeError as e:
                        logger.warning(f"Failed to decode SSE event: {e}")
        finally:
            if response is not None:
                response.close()

    def start_streaming(self) -> None:
        """Start SSE streaming in background thread."""
        if self._running:
            return

        self._running = True

        def stream_loop():
            reconnect_delay = 1
            while self._running:
                try:
                    for msg in self.stream_messages():
                        if not self._running:
                            break
                        for handler in list(self._handlers):
                            try:
                                handler(msg)
                            except Exception as e:
                                logger.error(f"Handler error: {e}")
                    reconnect_delay = 1
                except Exception as e:
                    logger.error(f"SSE error: {e}")
                    if self._running:
                        time.sleep(reconnect_delay)
                        reconnect_delay = min(reconnect_delay * 2, 60)

        self._thread = threading.Thread(target=stream_loop, daemon=True)
        self._thread.start()
        logger.info("SSE streaming started")

    def stop_streaming(self) -> None:
        """Stop SSE streaming."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=5)
        logger.info("SSE streaming stopped")
