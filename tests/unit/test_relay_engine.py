"""Tests for Informinator relay engine."""

import pytest
from unittest.mock import MagicMock, patch

from src.relay.engine import RelayEngine
from src.relay.session_manager import SessionManager


class TestRelayEngineHandleDM:
    """Tests for handle_dm method."""

    def setup_method(self):
        self.signal = MagicMock()
        self.signal.send_message.return_value = 1700000001000
        self.db = MagicMock()
        self.session_mgr = MagicMock()
        self.engine = RelayEngine(self.signal, self.db, self.session_mgr)

    def test_handle_dm_no_session_no_control_room(self):
        """DM from user with no session and no control room configured sends error."""
        self.session_mgr.get_session_for_user.return_value = None
        self.db.get_active_control_room.return_value = None

        result = self.engine.handle_dm(
            sender_uuid="unknown-user",
            sender_number="+15551111111",
            message_text="Hello",
            timestamp=1700000000000,
        )

        assert result is False
        self.signal.send_message.assert_called_once()
        call_args = self.signal.send_message.call_args
        message_text = call_args[0][0]
        assert "not fully configured" in message_text.lower()
        assert call_args[1]["recipient"] == "+15551111111"

    def test_handle_dm_no_session_creates_direct_dm(self, sample_room_pair):
        """DM from user with no session creates direct DM session and forwards."""
        self.session_mgr.get_session_for_user.return_value = None
        self.db.get_active_control_room.return_value = sample_room_pair

        # Create mock session for direct DM
        direct_session = MagicMock()
        direct_session.id = 2
        direct_session.user_uuid = "unknown-user"
        direct_session.user_name = "NewUser"
        direct_session.user_number = "+15551111111"
        direct_session.is_direct_dm = True
        self.session_mgr.get_or_create_direct_dm_session.return_value = (direct_session, True)
        self.session_mgr.get_display_name.return_value = "NewUser"

        result = self.engine.handle_dm(
            sender_uuid="unknown-user",
            sender_number="+15551111111",
            sender_name="NewUser",
            message_text="Hello",
            timestamp=1700000000000,
        )

        assert result is True
        # Should send greeting first (since is_new=True), then forward to control room
        assert self.signal.send_message.call_count == 2
        # First call is greeting to user
        greeting_call = self.signal.send_message.call_args_list[0]
        assert greeting_call[1]["recipient"] == "+15551111111"
        # Second call is forward to control room
        forward_call = self.signal.send_message.call_args_list[1]
        assert "[Direct]" in forward_call[1]["message"]
        assert "NewUser" in forward_call[1]["message"]

    def test_handle_dm_with_session(self, sample_session, sample_room_pair):
        """DM from user with active lobby session forwards to control room."""
        sample_session.is_direct_dm = False
        self.session_mgr.get_session_for_user.return_value = sample_session
        self.session_mgr.get_display_name.return_value = "Alice"
        self.db.get_room_pair_by_id.return_value = sample_room_pair
        # Mock lobby group for name lookup
        lobby_group = MagicMock()
        lobby_group.name = "Support Lobby"
        self.db.get_group_by_id.return_value = lobby_group

        result = self.engine.handle_dm(
            sender_uuid="user-uuid-abc",
            sender_number="+15551234567",
            message_text="I need help",
            timestamp=1700000001000,
        )

        assert result is True
        self.signal.send_message.assert_called_once()
        call_kwargs = self.signal.send_message.call_args[1]
        assert "[Support Lobby]" in call_kwargs["message"]
        assert "Alice" in call_kwargs["message"]
        assert "I need help" in call_kwargs["message"]
        assert call_kwargs["group_id"] == "control-group-456"

    def test_handle_dm_creates_relay_mapping(self, sample_session, sample_room_pair):
        """DM forwarding creates a relay mapping."""
        sample_session.is_direct_dm = False
        self.session_mgr.get_session_for_user.return_value = sample_session
        self.session_mgr.get_display_name.return_value = "Alice"
        self.db.get_room_pair_by_id.return_value = sample_room_pair
        # Mock lobby group for name lookup
        lobby_group = MagicMock()
        lobby_group.name = "Test Lobby"
        self.db.get_group_by_id.return_value = lobby_group

        self.engine.handle_dm(
            sender_uuid="user-uuid-abc",
            sender_number="+15551234567",
            message_text="Test",
            timestamp=1700000001000,
        )

        self.db.create_relay_mapping.assert_called_once_with(
            session_id=sample_session.id,
            forwarded_message_timestamp=1700000001000,
            original_sender_uuid="user-uuid-abc",
            direction="to_control",
        )


class TestRelayEngineHandleReply:
    """Tests for handle_reply_in_control method."""

    def setup_method(self):
        self.signal = MagicMock()
        self.signal.send_message.return_value = True
        self.db = MagicMock()
        self.session_mgr = MagicMock()
        self.engine = RelayEngine(self.signal, self.db, self.session_mgr)

    def test_reply_sends_dm_to_user(self, sample_relay_mapping, sample_session):
        """Reply in control room sends DM to original user."""
        sample_relay_mapping.session = sample_session
        self.db.get_relay_mapping_by_timestamp.return_value = sample_relay_mapping

        result = self.engine.handle_reply_in_control(
            control_group_id="control-group-456",
            reply_text="We can help you with that",
            quoted_timestamp=1700000000000,
            sender_uuid="admin-uuid",
        )

        assert result is True
        self.signal.send_message.assert_called_once_with(
            message="We can help you with that",
            recipient="+15551234567",
        )

    def test_reply_no_mapping_tries_join_reply(self):
        """Reply with no mapping falls through to join reply handler."""
        self.db.get_relay_mapping_by_timestamp.return_value = None
        self.db.get_room_pair_by_control.return_value = None

        result = self.engine.handle_reply_in_control(
            control_group_id="control-group-456",
            reply_text="Hello",
            quoted_timestamp=9999999999,
            sender_uuid="admin-uuid",
        )

        assert result is False


class TestRelayEngineMembership:
    """Tests for member join/leave handling."""

    def setup_method(self):
        self.signal = MagicMock()
        self.signal.send_message.return_value = True
        self.signal.get_own_uuid.return_value = "bot-uuid-000"
        self.db = MagicMock()
        self.session_mgr = MagicMock()
        self.engine = RelayEngine(self.signal, self.db, self.session_mgr)

    def test_member_joined_lobby(self, sample_room_pair, sample_session):
        """New member joining lobby gets greeted and control room notified."""
        self.db.get_room_pair_by_lobby.return_value = sample_room_pair
        # handle_member_join now returns (session, is_new) tuple
        self.session_mgr.handle_member_join.return_value = (sample_session, True)
        self.session_mgr.get_display_name.return_value = "Alice"

        result = self.engine.handle_member_joined(
            group_id="lobby-group-123",
            user_uuid="user-uuid-abc",
            user_name="Alice",
            user_number="+15551234567",
        )

        assert result is True
        # Greeting sent to lobby
        lobby_call = self.signal.send_message.call_args_list[0]
        assert lobby_call[1]["group_id"] == "lobby-group-123"
        assert lobby_call[1]["message"] == sample_room_pair.greeting_message
        # Notification sent to control
        control_call = self.signal.send_message.call_args_list[1]
        assert control_call[1]["group_id"] == "control-group-456"
        assert "Alice" in control_call[1]["message"]
        assert "joined" in control_call[1]["message"]

    def test_member_joined_non_lobby(self):
        """Member joining non-lobby group is ignored."""
        self.db.get_room_pair_by_lobby.return_value = None

        result = self.engine.handle_member_joined(
            group_id="random-group",
            user_uuid="user-uuid-abc",
        )

        assert result is False

    def test_bot_joining_ignored(self, sample_room_pair):
        """Bot itself joining is ignored."""
        self.db.get_room_pair_by_lobby.return_value = sample_room_pair

        result = self.engine.handle_member_joined(
            group_id="lobby-group-123",
            user_uuid="bot-uuid-000",
        )

        assert result is False

    def test_member_left_notifies_control(self, sample_room_pair, sample_session):
        """Member leaving lobby notifies control room."""
        self.db.get_room_pair_by_lobby.return_value = sample_room_pair
        self.db.get_active_session.return_value = sample_session
        self.session_mgr.get_display_name.return_value = "Alice"

        result = self.engine.handle_member_left(
            group_id="lobby-group-123",
            user_uuid="user-uuid-abc",
        )

        assert result is True
        self.session_mgr.handle_member_leave.assert_called_once()
        call_kwargs = self.signal.send_message.call_args[1]
        assert "Alice" in call_kwargs["message"]
        assert "left" in call_kwargs["message"]
