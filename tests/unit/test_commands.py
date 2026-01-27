"""Tests for Informinator command handler."""

import pytest
from unittest.mock import MagicMock, patch

from src.commands.handler import CommandHandler, command_reaction


class TestCommandReaction:
    """Tests for command_reaction context manager."""

    def test_success_sends_check_reaction(self):
        """Sends eye then check on success."""
        signal = MagicMock()

        with command_reaction(signal, "+15551234567", 1700000000000, group_id="group-123"):
            pass  # Command succeeds

        calls = signal.send_reaction.call_args_list
        assert calls[0][0][0] == "\U0001f440"  # eyes
        assert calls[1][0][0] == "\u2705"  # check

    def test_error_sends_x_reaction(self):
        """Sends eye then X on error."""
        signal = MagicMock()

        with pytest.raises(ValueError):
            with command_reaction(signal, "+15551234567", 1700000000000, group_id="group-123"):
                raise ValueError("Command failed")

        calls = signal.send_reaction.call_args_list
        assert calls[0][0][0] == "\U0001f440"  # eyes
        assert calls[1][0][0] == "\u274c"  # X


class TestCommandHandlerRouting:
    """Tests for command routing."""

    def setup_method(self):
        self.signal = MagicMock()
        self.db = MagicMock()
        self.relay = MagicMock()
        self.handler = CommandHandler(self.signal, self.db, self.relay)

    def test_non_command_returns_false(self):
        """Non-slash text is not handled."""
        result = self.handler.handle_command(
            "just a message", "group-123", "user-uuid", "+15551234567", 1700000000000
        )
        assert result is False

    def test_unknown_command_sends_error(self):
        """Unknown command sends error message."""
        result = self.handler.handle_command(
            "/unknown", "group-123", "user-uuid", "+15551234567", 1700000000000
        )
        assert result is True
        call_kwargs = self.signal.send_message.call_args[1]
        assert "Unknown command" in call_kwargs["message"]

    def test_help_command(self):
        """Help command lists available commands."""
        result = self.handler.handle_command(
            "/help", "group-123", "user-uuid", "+15551234567", 1700000000000
        )
        assert result is True
        call_kwargs = self.signal.send_message.call_args[1]
        assert "Commands" in call_kwargs["message"]
        assert "/setup" in call_kwargs["message"]
        assert "/status" in call_kwargs["message"]

    def test_help_command_in_dm(self):
        """Help in DM sends to recipient."""
        self.handler.handle_command(
            "/help", None, "user-uuid", "+15551234567", 1700000000000
        )
        call_kwargs = self.signal.send_message.call_args[1]
        assert call_kwargs["recipient"] == "+15551234567"

    def test_help_command_in_group(self):
        """Help in group sends to group."""
        self.handler.handle_command(
            "/help", "group-123", "user-uuid", "+15551234567", 1700000000000
        )
        call_kwargs = self.signal.send_message.call_args[1]
        assert call_kwargs["group_id"] == "group-123"


class TestSetupCommand:
    """Tests for /setup command."""

    def setup_method(self):
        self.signal = MagicMock()
        self.db = MagicMock()
        self.relay = MagicMock()
        self.handler = CommandHandler(self.signal, self.db, self.relay)

    def test_setup_requires_group(self):
        """Setup in DM sends error."""
        self.handler.handle_command(
            "/setup lobby", None, "user-uuid", "+15551234567", 1700000000000
        )
        call_kwargs = self.signal.send_message.call_args[1]
        assert "must be used in a group" in call_kwargs["message"]

    def test_setup_requires_admin(self):
        """Setup by non-admin sends error."""
        self.handler.handle_command(
            "/setup lobby", "group-123", "user-uuid", "+15551234567",
            1700000000000, is_admin=False
        )
        call_kwargs = self.signal.send_message.call_args[1]
        assert "admin" in call_kwargs["message"].lower()

    def test_setup_invalid_role(self):
        """Setup with invalid role sends usage."""
        self.handler.handle_command(
            "/setup invalid", "group-123", "user-uuid", "+15551234567",
            1700000000000, is_admin=True
        )
        call_kwargs = self.signal.send_message.call_args[1]
        assert "Usage" in call_kwargs["message"]

    def test_setup_lobby_creates_pending_pair(self):
        """Setup lobby creates pair with pending control when no control room exists."""
        self.db.get_room_pair_by_lobby.return_value = None
        self.db.get_room_pair_by_control.return_value = None
        self.db.get_active_control_room.return_value = None

        self.handler.handle_command(
            "/setup lobby", "group-123", "admin-uuid", "+15551234567",
            1700000000000, is_admin=True
        )

        self.db.create_room_pair.assert_called_once_with(
            lobby_group_id="group-123",
            control_group_id="__pending__",
            created_by="admin-uuid",
        )
        call_kwargs = self.signal.send_message.call_args[1]
        assert "lobby" in call_kwargs["message"].lower()

    def test_setup_lobby_auto_pairs_with_existing_control(self):
        """Setup lobby auto-pairs with existing control room."""
        self.db.get_room_pair_by_lobby.return_value = None
        self.db.get_room_pair_by_control.return_value = None

        active_control = MagicMock()
        active_control.control_group_id = "control-group-456"
        self.db.get_active_control_room.return_value = active_control

        control_group = MagicMock()
        control_group.name = "Test Control"
        self.db.get_group_by_id.return_value = control_group

        self.handler.handle_command(
            "/setup lobby", "group-123", "admin-uuid", "+15551234567",
            1700000000000, is_admin=True
        )

        self.db.create_room_pair.assert_called_once_with(
            lobby_group_id="group-123",
            control_group_id="control-group-456",
            created_by="admin-uuid",
        )
        call_kwargs = self.signal.send_message.call_args[1]
        assert "auto-paired" in call_kwargs["message"].lower()

    def test_setup_lobby_already_configured(self):
        """Setup lobby on existing lobby sends error."""
        self.db.get_room_pair_by_lobby.return_value = MagicMock()

        self.handler.handle_command(
            "/setup lobby", "group-123", "admin-uuid", "+15551234567",
            1700000000000, is_admin=True
        )

        self.db.create_room_pair.assert_not_called()
        call_kwargs = self.signal.send_message.call_args[1]
        assert "already configured" in call_kwargs["message"]

    def test_setup_lobby_already_control(self):
        """Setup lobby on existing control room sends error."""
        self.db.get_room_pair_by_lobby.return_value = None
        self.db.get_room_pair_by_control.return_value = MagicMock()

        self.handler.handle_command(
            "/setup lobby", "group-123", "admin-uuid", "+15551234567",
            1700000000000, is_admin=True
        )

        self.db.create_room_pair.assert_not_called()
        call_kwargs = self.signal.send_message.call_args[1]
        assert "control room" in call_kwargs["message"].lower()

    def test_setup_control_completes_pairing(self):
        """Setup control pairs with all pending lobbies."""
        self.db.get_room_pair_by_control.return_value = None
        self.db.get_room_pair_by_lobby.return_value = None
        self.db.get_active_control_room.return_value = None

        pending_pair = MagicMock()
        pending_pair.id = 1
        pending_pair.control_group_id = "__pending__"
        pending_pair.lobby_group_id = "lobby-group"
        self.db.get_all_pending_pairs.return_value = [pending_pair]

        lobby_group = MagicMock()
        lobby_group.name = "Test Lobby"
        self.db.get_group_by_id.return_value = lobby_group

        self.handler.handle_command(
            "/setup control", "control-group", "admin-uuid", "+15551234567",
            1700000000000, is_admin=True
        )

        self.db.update_room_pair.assert_called_once_with(1, control_group_id="control-group")
        call_kwargs = self.signal.send_message.call_args[1]
        assert "control room configured" in call_kwargs["message"].lower()

    def test_setup_control_no_pending_lobby(self):
        """Setup control with no pending lobbies sends error."""
        self.db.get_room_pair_by_control.return_value = None
        self.db.get_room_pair_by_lobby.return_value = None
        self.db.get_active_control_room.return_value = None
        self.db.get_all_pending_pairs.return_value = []

        self.handler.handle_command(
            "/setup control", "control-group", "admin-uuid", "+15551234567",
            1700000000000, is_admin=True
        )

        call_kwargs = self.signal.send_message.call_args[1]
        assert "no pending lobbies" in call_kwargs["message"].lower()

    def test_setup_control_rejected_when_exists(self):
        """Setup control rejected when a control room already exists."""
        self.db.get_room_pair_by_control.return_value = None
        self.db.get_room_pair_by_lobby.return_value = None

        active_control = MagicMock()
        active_control.control_group_id = "existing-control"
        self.db.get_active_control_room.return_value = active_control

        self.handler.handle_command(
            "/setup control", "new-control-group", "admin-uuid", "+15551234567",
            1700000000000, is_admin=True
        )

        self.db.update_room_pair.assert_not_called()
        call_kwargs = self.signal.send_message.call_args[1]
        assert "already configured" in call_kwargs["message"].lower()


class TestUnpairCommand:
    """Tests for /unpair command."""

    def setup_method(self):
        self.signal = MagicMock()
        self.db = MagicMock()
        self.relay = MagicMock()
        self.handler = CommandHandler(self.signal, self.db, self.relay)

    def test_unpair_removes_pairing(self):
        """Unpair deletes the room pair."""
        pair = MagicMock()
        pair.id = 1
        self.db.get_room_pair_by_lobby.return_value = pair

        self.handler.handle_command(
            "/unpair", "group-123", "admin-uuid", "+15551234567",
            1700000000000, is_admin=True
        )

        self.db.delete_room_pair.assert_called_once_with(1)

    def test_unpair_no_pairing(self):
        """Unpair with no pair sends error."""
        self.db.get_room_pair_by_lobby.return_value = None
        self.db.get_room_pair_by_control.return_value = None

        self.handler.handle_command(
            "/unpair", "group-123", "admin-uuid", "+15551234567",
            1700000000000, is_admin=True
        )

        self.db.delete_room_pair.assert_not_called()
        call_kwargs = self.signal.send_message.call_args[1]
        assert "not part of any pairing" in call_kwargs["message"]

    def test_unpair_requires_admin(self):
        """Unpair by non-admin sends error."""
        self.handler.handle_command(
            "/unpair", "group-123", "user-uuid", "+15551234567",
            1700000000000, is_admin=False
        )
        call_kwargs = self.signal.send_message.call_args[1]
        assert "admin" in call_kwargs["message"].lower()


class TestStatusCommand:
    """Tests for /status command."""

    def setup_method(self):
        self.signal = MagicMock()
        self.db = MagicMock()
        self.relay = MagicMock()
        self.handler = CommandHandler(self.signal, self.db, self.relay)

    def test_status_in_dm(self):
        """Status in DM shows running message."""
        self.handler.handle_command(
            "/status", None, "user-uuid", "+15551234567", 1700000000000
        )
        call_kwargs = self.signal.send_message.call_args[1]
        assert "running" in call_kwargs["message"].lower()

    def test_status_in_lobby(self):
        """Status in lobby shows role and pair info."""
        pair = MagicMock()
        pair.id = 1
        pair.control_group_id = "control-456"
        pair.anonymous_mode = False
        self.db.get_room_pair_by_lobby.return_value = pair
        self.db.get_group_by_id.return_value = MagicMock(name="Control Room")
        self.db.get_active_sessions_for_pair.return_value = [MagicMock(), MagicMock()]

        self.handler.handle_command(
            "/status", "lobby-123", "user-uuid", "+15551234567", 1700000000000
        )

        call_kwargs = self.signal.send_message.call_args[1]
        assert "Lobby" in call_kwargs["message"]

    def test_status_in_control(self):
        """Status in control room shows role."""
        self.db.get_room_pair_by_lobby.return_value = None
        pair = MagicMock()
        pair.id = 1
        pair.lobby_group_id = "lobby-123"
        pair.anonymous_mode = True
        self.db.get_room_pair_by_control.return_value = pair
        self.db.get_group_by_id.return_value = MagicMock(name="Lobby Room")
        self.db.get_active_sessions_for_pair.return_value = []

        self.handler.handle_command(
            "/status", "control-456", "user-uuid", "+15551234567", 1700000000000
        )

        call_kwargs = self.signal.send_message.call_args[1]
        assert "Control Room" in call_kwargs["message"]
        assert "On" in call_kwargs["message"]  # anonymous mode

    def test_status_unconfigured_room(self):
        """Status in unconfigured room shows hint."""
        self.db.get_room_pair_by_lobby.return_value = None
        self.db.get_room_pair_by_control.return_value = None

        self.handler.handle_command(
            "/status", "group-123", "user-uuid", "+15551234567", 1700000000000
        )

        call_kwargs = self.signal.send_message.call_args[1]
        assert "not configured" in call_kwargs["message"]

    def test_status_pending_lobby(self):
        """Status in pending lobby shows pending message."""
        pair = MagicMock()
        pair.control_group_id = "__pending__"
        self.db.get_room_pair_by_lobby.return_value = pair

        self.handler.handle_command(
            "/status", "lobby-123", "user-uuid", "+15551234567", 1700000000000
        )

        call_kwargs = self.signal.send_message.call_args[1]
        assert "pending" in call_kwargs["message"].lower()


class TestAnonymousCommand:
    """Tests for /anonymous command."""

    def setup_method(self):
        self.signal = MagicMock()
        self.db = MagicMock()
        self.relay = MagicMock()
        self.handler = CommandHandler(self.signal, self.db, self.relay)

    def test_anonymous_on(self):
        """Enables anonymous mode."""
        pair = MagicMock()
        pair.id = 1
        self.db.get_room_pair_by_lobby.return_value = pair

        self.handler.handle_command(
            "/anonymous on", "group-123", "admin-uuid", "+15551234567",
            1700000000000, is_admin=True
        )

        self.db.update_room_pair.assert_called_once_with(1, anonymous_mode=True)

    def test_anonymous_off(self):
        """Disables anonymous mode."""
        pair = MagicMock()
        pair.id = 1
        self.db.get_room_pair_by_lobby.return_value = pair

        self.handler.handle_command(
            "/anonymous off", "group-123", "admin-uuid", "+15551234567",
            1700000000000, is_admin=True
        )

        self.db.update_room_pair.assert_called_once_with(1, anonymous_mode=False)

    def test_anonymous_no_args_shows_current(self):
        """No args shows current mode."""
        pair = MagicMock()
        pair.id = 1
        pair.anonymous_mode = True
        self.db.get_room_pair_by_lobby.return_value = pair

        self.handler.handle_command(
            "/anonymous", "group-123", "admin-uuid", "+15551234567",
            1700000000000, is_admin=True
        )

        self.db.update_room_pair.assert_not_called()
        call_kwargs = self.signal.send_message.call_args[1]
        assert "On" in call_kwargs["message"]

    def test_anonymous_requires_admin(self):
        """Anonymous by non-admin sends error."""
        self.handler.handle_command(
            "/anonymous on", "group-123", "user-uuid", "+15551234567",
            1700000000000, is_admin=False
        )
        call_kwargs = self.signal.send_message.call_args[1]
        assert "admin" in call_kwargs["message"].lower()


class TestGreetingCommand:
    """Tests for /greeting command."""

    def setup_method(self):
        self.signal = MagicMock()
        self.db = MagicMock()
        self.relay = MagicMock()
        self.handler = CommandHandler(self.signal, self.db, self.relay)

    def test_greeting_set(self):
        """Sets a new greeting message."""
        pair = MagicMock()
        pair.id = 1
        self.db.get_room_pair_by_lobby.return_value = pair

        self.handler.handle_command(
            "/greeting Welcome to the channel!",
            "group-123", "admin-uuid", "+15551234567",
            1700000000000, is_admin=True
        )

        self.db.update_room_pair.assert_called_once_with(
            1, greeting_message="Welcome to the channel!"
        )

    def test_greeting_no_args_shows_current(self):
        """No args shows current greeting."""
        pair = MagicMock()
        pair.id = 1
        pair.greeting_message = "Current greeting"
        self.db.get_room_pair_by_lobby.return_value = pair

        self.handler.handle_command(
            "/greeting", "group-123", "admin-uuid", "+15551234567",
            1700000000000, is_admin=True
        )

        self.db.update_room_pair.assert_not_called()
        call_kwargs = self.signal.send_message.call_args[1]
        assert "Current greeting" in call_kwargs["message"]

    def test_greeting_requires_admin(self):
        """Greeting by non-admin sends error."""
        self.handler.handle_command(
            "/greeting Hello", "group-123", "user-uuid", "+15551234567",
            1700000000000, is_admin=False
        )
        call_kwargs = self.signal.send_message.call_args[1]
        assert "admin" in call_kwargs["message"].lower()


class TestDMCommand:
    """Tests for /dm command."""

    def setup_method(self):
        self.signal = MagicMock()
        self.db = MagicMock()
        self.relay = MagicMock()
        self.handler = CommandHandler(self.signal, self.db, self.relay)

    def test_dm_in_lobby_calls_relay(self):
        """DM command in lobby calls relay engine."""
        pair = MagicMock()
        self.db.get_room_pair_by_lobby.return_value = pair
        self.relay.handle_dm_request.return_value = True

        self.handler.handle_command(
            "/dm", "lobby-123", "user-uuid", "+15551234567", 1700000000000
        )

        self.relay.handle_dm_request.assert_called_once_with(
            "lobby-123", "user-uuid", "+15551234567"
        )

    def test_dm_not_in_lobby(self):
        """DM command outside lobby sends error."""
        self.db.get_room_pair_by_lobby.return_value = None

        self.handler.handle_command(
            "/dm", "random-group", "user-uuid", "+15551234567", 1700000000000
        )

        self.relay.handle_dm_request.assert_not_called()
        call_kwargs = self.signal.send_message.call_args[1]
        assert "lobby" in call_kwargs["message"].lower()

    def test_dm_in_dm(self):
        """DM command in DM sends already-in-dm message."""
        self.handler.handle_command(
            "/dm", None, "user-uuid", "+15551234567", 1700000000000
        )
        call_kwargs = self.signal.send_message.call_args[1]
        assert "already" in call_kwargs["message"].lower()


class TestRejoinCommand:
    """Tests for /rejoin command."""

    def setup_method(self):
        self.signal = MagicMock()
        self.db = MagicMock()
        self.relay = MagicMock()
        self.handler = CommandHandler(self.signal, self.db, self.relay)

    def test_rejoin_invites_to_lobby(self):
        """Rejoin invites admin to lobby."""
        pair = MagicMock()
        pair.lobby_group_id = "lobby-123"
        pair.control_group_id = "control-456"
        lobby_group = MagicMock()
        lobby_group.name = "Test Lobby"
        self.db.get_all_room_pairs.return_value = [pair]
        self.db.get_group_by_id.return_value = lobby_group
        self.signal.invite_to_group.return_value = True

        self.handler.handle_command(
            "/rejoin", "control-456", "admin-uuid", "+15551234567",
            1700000000000, is_admin=True
        )

        self.signal.invite_to_group.assert_called_once_with("lobby-123", "+15551234567")

    def test_rejoin_not_control_room(self):
        """Rejoin outside control room sends error."""
        self.db.get_all_room_pairs.return_value = []

        self.handler.handle_command(
            "/rejoin", "random-group", "admin-uuid", "+15551234567",
            1700000000000, is_admin=True
        )

        self.signal.invite_to_group.assert_not_called()
        call_kwargs = self.signal.send_message.call_args[1]
        assert "control room" in call_kwargs["message"].lower()

    def test_rejoin_requires_admin(self):
        """Rejoin by non-admin sends error."""
        self.handler.handle_command(
            "/rejoin", "control-456", "user-uuid", "+15551234567",
            1700000000000, is_admin=False
        )
        call_kwargs = self.signal.send_message.call_args[1]
        assert "admin" in call_kwargs["message"].lower()
