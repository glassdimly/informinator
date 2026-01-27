"""Session lifecycle management for Informinator."""

import logging
from typing import Optional, Tuple

from ..database.repository import DatabaseRepository
from ..database.models import ActiveSession, RoomPair

logger = logging.getLogger(__name__)


class SessionManager:
    """Manages user sessions in lobby rooms."""

    def __init__(self, db: DatabaseRepository):
        self.db = db

    def handle_member_join(
        self,
        room_pair: RoomPair,
        user_uuid: str,
        user_name: Optional[str] = None,
        user_number: Optional[str] = None,
    ) -> Tuple[ActiveSession, bool]:
        """Handle a new member joining a lobby.

        Creates a session and assigns a pseudonym if anonymous mode is enabled.

        Returns:
            Tuple of (ActiveSession, is_new) where is_new indicates if session was just created
        """
        # Check if user already has an active session in this pair
        existing = self.db.get_active_session(room_pair.id, user_uuid)
        if existing:
            # Update session if we now have info that was missing before
            updates = {}
            if user_number and not existing.user_number:
                updates["user_number"] = user_number
            if user_name and not existing.user_name:
                updates["user_name"] = user_name
            if updates:
                self.db.update_session(existing.id, **updates)
                for key, val in updates.items():
                    setattr(existing, key, val)
                logger.info(f"Updated session for user {user_uuid[:8]} with {list(updates.keys())}")
            else:
                logger.debug(f"User {user_uuid[:8]} already has active session in pair {room_pair.id}")
            return existing, False

        # Assign pseudonym if anonymous mode
        pseudonym = None
        if room_pair.anonymous_mode:
            pseudonym = self.db.get_next_pseudonym(room_pair.id)

        session = self.db.create_session(
            room_pair_id=room_pair.id,
            user_uuid=user_uuid,
            user_name=user_name,
            user_number=user_number,
            pseudonym=pseudonym,
        )

        logger.info(
            f"Created session for user {user_uuid[:8]} in pair {room_pair.id} "
            f"(pseudonym: {pseudonym or 'none'})"
        )
        return session, True

    def handle_member_leave(self, room_pair: RoomPair, user_uuid: str) -> Optional[ActiveSession]:
        """Handle a member leaving a lobby.

        Ends their active session.

        Returns:
            The ended session, or None if no active session found
        """
        active_session = self.db.get_active_session(room_pair.id, user_uuid)
        if not active_session:
            logger.debug(f"No active session for user {user_uuid[:8]} in pair {room_pair.id}")
            return None

        ended = self.db.end_session(active_session.id)
        logger.info(f"Ended session for user {user_uuid[:8]} in pair {room_pair.id}")
        return ended

    def get_display_name(self, session: ActiveSession, room_pair: Optional[RoomPair] = None) -> str:
        """Get the display name for a user based on room pair settings.

        For direct DM users (no room_pair), always use real identity.
        For lobby users, returns pseudonym in anonymous mode, otherwise real name/number.
        """
        # Direct DM users - always use real identity
        if session.is_direct_dm or room_pair is None:
            if session.user_name:
                return session.user_name
            if session.user_number:
                return session.user_number
            return session.user_uuid[:8] + "..."

        # Lobby users - respect anonymous mode
        if room_pair.anonymous_mode and session.pseudonym:
            return session.pseudonym
        if session.user_name:
            return session.user_name
        if session.user_number:
            return session.user_number
        return session.user_uuid[:8] + "..."

    def get_session_for_user(self, user_uuid: str) -> Optional[ActiveSession]:
        """Find an active session for a user (lobby or direct DM).

        Prioritizes lobby sessions over direct DM sessions.
        """
        # First check lobby sessions
        lobby_session = self.db.get_active_session_by_user(user_uuid)
        if lobby_session:
            return lobby_session

        # Fall back to direct DM session
        return self.db.get_direct_dm_session(user_uuid)

    def get_or_create_direct_dm_session(
        self,
        user_uuid: str,
        user_name: Optional[str] = None,
        user_number: Optional[str] = None,
    ) -> Tuple[ActiveSession, bool]:
        """Get or create a session for a direct DM user (no lobby).

        Returns:
            Tuple of (ActiveSession, is_new) where is_new indicates if greeting should be sent
        """
        existing = self.db.get_direct_dm_session(user_uuid)
        if existing:
            # Update info if missing
            updates = {}
            if user_number and not existing.user_number:
                updates["user_number"] = user_number
            if user_name and not existing.user_name:
                updates["user_name"] = user_name
            if updates:
                self.db.update_session(existing.id, **updates)
                for key, val in updates.items():
                    setattr(existing, key, val)
                logger.info(f"Updated direct DM session for user {user_uuid[:8]} with {list(updates.keys())}")
            return existing, False

        session = self.db.create_direct_dm_session(
            user_uuid=user_uuid,
            user_name=user_name,
            user_number=user_number,
        )
        logger.info(f"Created direct DM session for user {user_uuid[:8]}")
        return session, True
