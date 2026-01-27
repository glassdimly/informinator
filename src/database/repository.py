"""Database repository for CRUD operations - Informinator."""

import logging
import os
import re
import string
import threading
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Dict, Any

from sqlalchemy import create_engine, func, text
from sqlalchemy.orm import sessionmaker, Session, joinedload

from .models import Base, Group, RoomPair, ActiveSession, RelayMapping

logger = logging.getLogger(__name__)


class DatabaseRepository:
    """Repository pattern for database operations with encryption."""

    def __init__(self, db_path: str, encryption_key: str = None):
        """Initialize the database connection with encryption.

        Args:
            db_path: Path to SQLite database file
            encryption_key: Encryption key for database (required)

        Raises:
            ValueError: If encryption_key is not provided or too short
        """
        self.db_path = db_path

        if not encryption_key:
            encryption_key = os.getenv('ENCRYPTION_KEY')

        if not encryption_key:
            raise ValueError(
                "ENCRYPTION_KEY environment variable is required for Informinator. "
                "Set it in your .env file or pass it directly."
            )

        if len(encryption_key) < 16:
            raise ValueError(
                "ENCRYPTION_KEY must be at least 16 characters (128 bits) for secure encryption. "
                "Generate a strong key with: python -c \"import secrets; print(secrets.token_urlsafe(32))\""
            )

        self.encryption_key = encryption_key

        try:
            import pysqlcipher3.dbapi2 as sqlcipher

            class ConnectionWrapper:
                """Wrapper around pysqlcipher3 connection to handle API differences."""

                def __init__(self, conn):
                    self._conn = conn

                def create_function(self, name, num_params, func, deterministic=False):
                    return self._conn.create_function(name, num_params, func)

                def __getattr__(self, name):
                    return getattr(self._conn, name)

            key = self.encryption_key
            # Validate key contains only safe characters for PRAGMA interpolation
            # (SQLCipher PRAGMA key does not support parameterized binding)
            if not re.match(r'^[a-zA-Z0-9_\-+=/.]+$', key):
                raise ValueError(
                    "ENCRYPTION_KEY contains invalid characters. "
                    "Only alphanumeric characters and _-+=/.are allowed."
                )

            def connection_creator():
                conn = sqlcipher.connect(db_path, check_same_thread=False)
                cursor = conn.cursor()
                escaped_key = key.replace("'", "''")
                cursor.execute(f"PRAGMA key = '{escaped_key}'")
                cursor.close()
                return ConnectionWrapper(conn)

            self.engine = create_engine(
                "sqlite://",
                creator=connection_creator,
                echo=False
            )

        except ImportError:
            if not os.getenv("ALLOW_UNENCRYPTED_DB"):
                raise RuntimeError(
                    "SQLCipher (pysqlcipher3) is not installed and database encryption is required. "
                    "Install pysqlcipher3 or set ALLOW_UNENCRYPTED_DB=true to allow unencrypted storage."
                )
            self.engine = create_engine(
                f"sqlite:///{db_path}",
                echo=False,
                connect_args={'check_same_thread': False}
            )
            logger.warning("SQLCipher not available. Database is NOT encrypted!")

        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        self._pseudonym_lock = threading.Lock()
        self._create_tables()
        self._run_migrations()

    def _create_tables(self):
        """Create all tables if they don't exist."""
        Base.metadata.create_all(self.engine)

    def _run_migrations(self):
        """Run any needed schema migrations."""
        with self.engine.connect() as conn:
            # Check if control_group_id has a UNIQUE constraint that needs removing
            # (to support multiple lobbies per control room)
            result = conn.execute(text("PRAGMA index_list('room_pairs')"))
            rows = result.fetchall()
            needs_migration = False
            for row in rows:
                index_name = row[1]
                is_unique = row[2]
                if is_unique and 'control_group_id' in index_name:
                    needs_migration = True
                    break

            if not needs_migration:
                # Also check by inspecting index columns
                for row in rows:
                    index_name = row[1]
                    is_unique = row[2]
                    if is_unique:
                        cols = conn.execute(text(f"PRAGMA index_info('{index_name}')")).fetchall()
                        col_names = [c[2] for c in cols]
                        if col_names == ['control_group_id']:
                            needs_migration = True
                            break

            if needs_migration:
                logger.info("Migrating room_pairs: removing UNIQUE constraint on control_group_id")
                conn.execute(text("""
                    CREATE TABLE room_pairs_new (
                        id INTEGER PRIMARY KEY,
                        lobby_group_id VARCHAR(255) NOT NULL UNIQUE,
                        control_group_id VARCHAR(255) NOT NULL,
                        anonymous_mode BOOLEAN NOT NULL DEFAULT 0,
                        greeting_message TEXT,
                        created_by VARCHAR(255) NOT NULL,
                        created_at DATETIME,
                        updated_at DATETIME,
                        FOREIGN KEY(lobby_group_id) REFERENCES groups(group_id),
                        FOREIGN KEY(control_group_id) REFERENCES groups(group_id)
                    )
                """))
                conn.execute(text("""
                    INSERT INTO room_pairs_new
                    SELECT id, lobby_group_id, control_group_id, anonymous_mode,
                           greeting_message, created_by, created_at, updated_at
                    FROM room_pairs
                """))
                conn.execute(text("DROP TABLE room_pairs"))
                conn.execute(text("ALTER TABLE room_pairs_new RENAME TO room_pairs"))
                conn.commit()
                logger.info("Migration complete: room_pairs table rebuilt")

            # Check if active_sessions needs is_direct_dm column OR room_pair_id is still NOT NULL
            result = conn.execute(text("PRAGMA table_info('active_sessions')"))
            table_info = result.fetchall()
            columns = [row[1] for row in table_info]

            needs_table_rebuild = False
            if 'is_direct_dm' not in columns:
                needs_table_rebuild = True
            else:
                # Check if room_pair_id is nullable (notnull = 0 means nullable)
                for row in table_info:
                    if row[1] == 'room_pair_id' and row[3] == 1:  # notnull = 1 means NOT NULL
                        needs_table_rebuild = True
                        break

            if needs_table_rebuild:
                logger.info("Migrating active_sessions: rebuilding table for direct DM support")
                # SQLite doesn't support ALTER COLUMN, so we rebuild the table
                conn.execute(text("""
                    CREATE TABLE active_sessions_new (
                        id INTEGER PRIMARY KEY,
                        room_pair_id INTEGER,
                        user_uuid VARCHAR(255) NOT NULL,
                        user_name VARCHAR(255),
                        user_number VARCHAR(50),
                        pseudonym VARCHAR(50),
                        is_direct_dm BOOLEAN NOT NULL DEFAULT 0,
                        join_notification_timestamp BIGINT,
                        status VARCHAR(20) NOT NULL DEFAULT 'active',
                        joined_at DATETIME,
                        left_at DATETIME,
                        FOREIGN KEY(room_pair_id) REFERENCES room_pairs(id) ON DELETE CASCADE
                    )
                """))
                # Copy existing data (is_direct_dm defaults to 0 for existing rows)
                if 'is_direct_dm' in columns:
                    conn.execute(text("""
                        INSERT INTO active_sessions_new
                        SELECT id, room_pair_id, user_uuid, user_name, user_number, pseudonym,
                               is_direct_dm, join_notification_timestamp, status, joined_at, left_at
                        FROM active_sessions
                    """))
                else:
                    conn.execute(text("""
                        INSERT INTO active_sessions_new
                        SELECT id, room_pair_id, user_uuid, user_name, user_number, pseudonym,
                               0, join_notification_timestamp, status, joined_at, left_at
                        FROM active_sessions
                    """))
                conn.execute(text("DROP TABLE active_sessions"))
                conn.execute(text("ALTER TABLE active_sessions_new RENAME TO active_sessions"))
                conn.commit()
                logger.info("Migration complete: active_sessions table rebuilt with direct DM support")

    def get_session(self) -> Session:
        """Get a new database session."""
        return self.Session()

    # --- Group operations ---

    def create_group(self, group_id: str, name: str, description: str = None) -> Group:
        """Create or update a group."""
        with self.get_session() as session:
            group = session.query(Group).filter_by(group_id=group_id).first()
            if group:
                group.name = name
                group.description = description
                group.updated_at = datetime.now(timezone.utc)
            else:
                group = Group(group_id=group_id, name=name, description=description)
                session.add(group)
            session.commit()
            session.refresh(group)
            return group

    def get_group_by_id(self, group_id: str) -> Optional[Group]:
        """Get a group by its Signal group ID."""
        with self.get_session() as session:
            return session.query(Group).filter_by(group_id=group_id).first()

    def get_all_groups(self) -> List[Group]:
        """Get all groups."""
        with self.get_session() as session:
            return session.query(Group).all()

    # --- Room Pair operations ---

    def create_room_pair(
        self,
        lobby_group_id: str,
        control_group_id: str,
        created_by: str,
        greeting_message: str = None,
        anonymous_mode: bool = False,
    ) -> RoomPair:
        """Create a new lobby-control room pairing."""
        with self.get_session() as session:
            pair = RoomPair(
                lobby_group_id=lobby_group_id,
                control_group_id=control_group_id,
                created_by=created_by,
                anonymous_mode=anonymous_mode,
            )
            if greeting_message:
                pair.greeting_message = greeting_message
            session.add(pair)
            session.commit()
            session.refresh(pair)
            return pair

    def get_room_pair_by_lobby(self, lobby_group_id: str) -> Optional[RoomPair]:
        """Get room pair by lobby group ID."""
        with self.get_session() as session:
            return session.query(RoomPair).filter_by(lobby_group_id=lobby_group_id).first()

    def get_room_pair_by_control(self, control_group_id: str) -> Optional[RoomPair]:
        """Get room pair by control group ID."""
        with self.get_session() as session:
            return session.query(RoomPair).filter_by(control_group_id=control_group_id).first()

    def get_room_pair_by_id(self, pair_id: int) -> Optional[RoomPair]:
        """Get room pair by database ID."""
        with self.get_session() as session:
            return session.query(RoomPair).filter_by(id=pair_id).first()

    def get_all_room_pairs(self) -> List[RoomPair]:
        """Get all room pairs."""
        with self.get_session() as session:
            return (
                session.query(RoomPair)
                .options(
                    joinedload(RoomPair.lobby_group),
                    joinedload(RoomPair.control_group),
                )
                .all()
            )

    def get_pending_pair_by_creator(self, creator_uuid: str) -> Optional[RoomPair]:
        """Get a pending room pair created by a specific user.

        A pending pair has control_group_id not yet assigned (awaiting /setup control).
        """
        with self.get_session() as session:
            return (
                session.query(RoomPair)
                .filter_by(control_group_id="__pending__", created_by=creator_uuid)
                .first()
            )

    def get_all_pending_pairs(self) -> List[RoomPair]:
        """Get all pending room pairs (awaiting control room assignment)."""
        with self.get_session() as session:
            return (
                session.query(RoomPair)
                .filter_by(control_group_id="__pending__")
                .all()
            )

    def get_active_control_room(self) -> Optional[RoomPair]:
        """Get the active control room pair (if one exists).

        Returns the first room pair with a non-pending control_group_id,
        since the system is locked to a single control room.
        """
        with self.get_session() as session:
            return (
                session.query(RoomPair)
                .filter(RoomPair.control_group_id != "__pending__")
                .first()
            )

    def update_room_pair(self, pair_id: int, **kwargs) -> Optional[RoomPair]:
        """Update a room pair's settings."""
        with self.get_session() as session:
            pair = session.query(RoomPair).filter_by(id=pair_id).first()
            if not pair:
                return None
            for key, value in kwargs.items():
                if hasattr(pair, key):
                    setattr(pair, key, value)
            pair.updated_at = datetime.now(timezone.utc)
            session.commit()
            session.refresh(pair)
            return pair

    def delete_room_pair(self, pair_id: int) -> bool:
        """Delete a room pair (cascades to sessions and mappings)."""
        with self.get_session() as session:
            pair = session.query(RoomPair).filter_by(id=pair_id).first()
            if not pair:
                return False
            session.delete(pair)
            session.commit()
            return True

    # --- Session operations ---

    def create_session(
        self,
        room_pair_id: int,
        user_uuid: str,
        user_name: str = None,
        user_number: str = None,
        pseudonym: str = None,
    ) -> ActiveSession:
        """Create a new active session for a user in a lobby."""
        with self.get_session() as session:
            active_session = ActiveSession(
                room_pair_id=room_pair_id,
                user_uuid=user_uuid,
                user_name=user_name,
                user_number=user_number,
                pseudonym=pseudonym,
            )
            session.add(active_session)
            session.commit()
            session.refresh(active_session)
            return active_session

    def get_active_session(self, room_pair_id: int, user_uuid: str) -> Optional[ActiveSession]:
        """Get an active session for a user in a specific room pair."""
        with self.get_session() as session:
            return (
                session.query(ActiveSession)
                .filter_by(room_pair_id=room_pair_id, user_uuid=user_uuid, status="active")
                .first()
            )

    def get_active_session_by_user(self, user_uuid: str) -> Optional[ActiveSession]:
        """Get the most recent active LOBBY session for a user (excludes direct DMs)."""
        with self.get_session() as session:
            return (
                session.query(ActiveSession)
                .filter_by(user_uuid=user_uuid, status="active")
                .filter(ActiveSession.room_pair_id.isnot(None))  # Exclude direct DMs
                .options(joinedload(ActiveSession.room_pair))
                .order_by(ActiveSession.joined_at.desc())
                .first()
            )

    def get_direct_dm_session(self, user_uuid: str) -> Optional[ActiveSession]:
        """Get an active direct DM session for a user (no lobby association)."""
        with self.get_session() as session:
            return (
                session.query(ActiveSession)
                .filter_by(user_uuid=user_uuid, status="active", is_direct_dm=True)
                .first()
            )

    def create_direct_dm_session(
        self,
        user_uuid: str,
        user_name: str = None,
        user_number: str = None,
    ) -> ActiveSession:
        """Create a session for a direct DM user (no lobby)."""
        with self.get_session() as session:
            active_session = ActiveSession(
                room_pair_id=None,
                user_uuid=user_uuid,
                user_name=user_name,
                user_number=user_number,
                is_direct_dm=True,
            )
            session.add(active_session)
            session.commit()
            session.refresh(active_session)
            return active_session

    def get_active_sessions_for_pair(self, room_pair_id: int) -> List[ActiveSession]:
        """Get all active sessions for a room pair."""
        with self.get_session() as session:
            return (
                session.query(ActiveSession)
                .filter_by(room_pair_id=room_pair_id, status="active")
                .all()
            )

    def update_session(self, session_id: int, **kwargs) -> Optional[ActiveSession]:
        """Update a session's fields."""
        with self.get_session() as session:
            active_session = session.query(ActiveSession).filter_by(id=session_id).first()
            if not active_session:
                return None
            for key, value in kwargs.items():
                if hasattr(active_session, key):
                    setattr(active_session, key, value)
            session.commit()
            session.refresh(active_session)
            return active_session

    def end_session(self, session_id: int) -> Optional[ActiveSession]:
        """Mark a session as left."""
        with self.get_session() as session:
            active_session = session.query(ActiveSession).filter_by(id=session_id).first()
            if not active_session:
                return None
            active_session.status = "left"
            active_session.left_at = datetime.now(timezone.utc)
            session.commit()
            session.refresh(active_session)
            return active_session

    def get_next_pseudonym(self, room_pair_id: int) -> str:
        """Get the next available pseudonym for a room pair.

        Assigns sequential letters: "User A", "User B", ..., "User Z",
        then "User AA", "User AB", etc.

        Thread-safe: uses a lock to prevent duplicate pseudonym assignment.
        """
        with self._pseudonym_lock:
            with self.get_session() as session:
                # Count all sessions (active and left) to get next index
                count = (
                    session.query(func.count(ActiveSession.id))
                    .filter_by(room_pair_id=room_pair_id)
                    .scalar()
                    or 0
                )

                # Convert count to letter(s)
                if count < 26:
                    letter = string.ascii_uppercase[count]
                else:
                    first = string.ascii_uppercase[(count // 26) - 1]
                    second = string.ascii_uppercase[count % 26]
                    letter = first + second

                return f"User {letter}"

    # --- Relay Mapping operations ---

    def create_relay_mapping(
        self,
        session_id: int,
        forwarded_message_timestamp: int,
        original_sender_uuid: str,
        direction: str,
    ) -> RelayMapping:
        """Create a relay mapping for reply routing."""
        with self.get_session() as session:
            mapping = RelayMapping(
                session_id=session_id,
                forwarded_message_timestamp=forwarded_message_timestamp,
                original_sender_uuid=original_sender_uuid,
                direction=direction,
            )
            session.add(mapping)
            session.commit()
            session.refresh(mapping)
            return mapping

    def get_relay_mapping_by_timestamp(self, forwarded_timestamp: int) -> Optional[RelayMapping]:
        """Look up a relay mapping by the forwarded message timestamp."""
        with self.get_session() as session:
            return (
                session.query(RelayMapping)
                .filter_by(forwarded_message_timestamp=forwarded_timestamp)
                .options(joinedload(RelayMapping.session))
                .first()
            )

    def cleanup_old_mappings(self, hours: int = 72) -> int:
        """Delete relay mappings older than the specified hours."""
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        with self.get_session() as session:
            count = (
                session.query(RelayMapping)
                .filter(RelayMapping.created_at < cutoff)
                .delete(synchronize_session=False)
            )
            session.commit()
            return count

    # --- Stats ---

    def get_relay_stats(self) -> Dict[str, Any]:
        """Get relay statistics for the dashboard."""
        with self.get_session() as session:
            active_pairs = session.query(func.count(RoomPair.id)).scalar() or 0

            active_sessions = (
                session.query(func.count(ActiveSession.id))
                .filter_by(status="active")
                .scalar()
                or 0
            )

            # Relays in the last 24 hours
            day_ago = datetime.now(timezone.utc) - timedelta(hours=24)
            relays_today = (
                session.query(func.count(RelayMapping.id))
                .filter(RelayMapping.created_at >= day_ago)
                .scalar()
                or 0
            )

            total_relays = session.query(func.count(RelayMapping.id)).scalar() or 0

            return {
                "active_pairs": active_pairs,
                "active_sessions": active_sessions,
                "relays_today": relays_today,
                "total_relays": total_relays,
            }
