from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TypeVar

from src.application.observability import Observation
from src.core.ids import ProfileId, RunId, SessionId

_T = TypeVar("_T")
_MAX_ID = (1 << 63) - 1
_SESSION_COLUMNS = "session_id, profile_id, title, created_at, updated_at"
_EVENT_COLUMNS = (
    "event_id, kind, session_id, run_id, status, journal_version, journal_sequence, created_at"
)


class ControlStoreError(RuntimeError):
    """The local control database could not complete an operation."""

    def __init__(self) -> None:
        super().__init__("Local control database operation failed")


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _validate_timestamp(value: str) -> None:
    if type(value) is not str or len(value) != 20:
        raise ValueError("Invalid timestamp")
    parsed = datetime.fromisoformat(value)
    if parsed.isoformat(timespec="seconds").replace("+00:00", "Z") != value:
        raise ValueError("Invalid timestamp")


@dataclass(frozen=True, slots=True)
class SessionRecord:
    session_id: str
    profile_id: str
    title: str | None
    created_at: str
    updated_at: str

    def __post_init__(self) -> None:
        SessionId(self.session_id)
        ProfileId(self.profile_id)
        if self.title is not None and (
            type(self.title) is not str or len(self.title.encode("utf-8")) > 256
        ):
            raise ValueError("Invalid session title")
        _validate_timestamp(self.created_at)
        _validate_timestamp(self.updated_at)
        if self.updated_at < self.created_at:
            raise ValueError("Invalid session timestamps")


@dataclass(frozen=True, slots=True)
class ServiceEvent:
    event_id: int
    kind: str
    session_id: str
    run_id: str
    status: str
    journal_version: int
    journal_sequence: int
    created_at: str

    def __post_init__(self) -> None:
        if type(self.event_id) is not int or not 1 <= self.event_id <= _MAX_ID:
            raise ValueError("Invalid event ID")
        _validate_observation(
            Observation(
                self.kind,
                self.session_id,
                self.run_id,
                self.status,
                self.journal_version,
                self.journal_sequence,
            )
        )
        _validate_timestamp(self.created_at)


def _validate_observation(observation: Observation) -> None:
    SessionId(observation.session_id)
    RunId(observation.run_id)
    for value in (observation.kind, observation.status):
        if not value.isascii() or not all(c.isalnum() or c in "._-" for c in value):
            raise ValueError("Invalid event label")


def _limit(value: int) -> None:
    if type(value) is not int or not 1 <= value <= 1_024:
        raise ValueError("Invalid list limit")


class SQLiteControlStore:
    def __init__(self, path: Path) -> None:
        if not path.is_absolute():
            raise ValueError("Control database path must be absolute")
        self._path = path
        self._lock = asyncio.Lock()
        self._opened = False

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self._path, timeout=2.0)
        try:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA synchronous = FULL")
            with db:
                yield db
        finally:
            db.close()

    def _transaction(self, action: Callable[[sqlite3.Connection], _T]) -> _T:
        try:
            with self._connection() as db:
                return action(db)
        except (OSError, sqlite3.Error, TypeError, ValueError):
            raise ControlStoreError from None

    async def _run(self, action: Callable[[sqlite3.Connection], _T]) -> _T:
        async with self._lock:
            if not self._opened:
                raise ControlStoreError
            return await asyncio.to_thread(self._transaction, action)

    async def open(self) -> None:
        def initialize(db: sqlite3.Connection) -> None:
            if db.execute("PRAGMA journal_mode = WAL").fetchone() != ("wal",):
                raise ControlStoreError
            (version,) = db.execute("PRAGMA user_version").fetchone()
            if version == 0:
                db.executescript(_SCHEMA)
            elif version not in (1, 2):
                raise ControlStoreError
            if version < 2:
                db.executescript(_ARCHIVE_SCHEMA)
            db.execute(f"SELECT {_SESSION_COLUMNS} FROM sessions LIMIT 0")
            db.execute(f"SELECT {_EVENT_COLUMNS} FROM events LIMIT 0")

        async with self._lock:
            if not self._opened:
                await asyncio.to_thread(self._transaction, initialize)
                self._opened = True

    async def close(self) -> None:
        async with self._lock:
            self._opened = False

    async def upsert_session(self, record: SessionRecord) -> SessionRecord:
        def write(db: sqlite3.Connection) -> SessionRecord:
            row = db.execute(
                f"""INSERT INTO sessions ({_SESSION_COLUMNS}) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    title = excluded.title, updated_at = excluded.updated_at
                WHERE sessions.profile_id = excluded.profile_id
                    AND sessions.created_at = excluded.created_at
                    AND sessions.updated_at <= excluded.updated_at
                RETURNING {_SESSION_COLUMNS}""",
                (
                    record.session_id,
                    record.profile_id,
                    record.title,
                    record.created_at,
                    record.updated_at,
                ),
            ).fetchone()
            if row is None:
                raise ControlStoreError
            return SessionRecord(*row)

        return await self._run(write)

    async def get_session(self, session_id: str) -> SessionRecord | None:
        SessionId(session_id)

        def read(db: sqlite3.Connection) -> SessionRecord | None:
            row = db.execute(
                f"""SELECT {_SESSION_COLUMNS} FROM sessions WHERE session_id = ?
                AND NOT EXISTS (
                    SELECT 1 FROM archived_sessions WHERE archived_sessions.session_id = sessions.session_id
                )""",
                (session_id,),
            ).fetchone()
            return None if row is None else SessionRecord(*row)

        return await self._run(read)

    async def list_sessions(
        self,
        *,
        limit: int,
        before: str | None = None,
        profile_id: str | None = None,
        archived: bool = False,
    ) -> tuple[SessionRecord, ...]:
        _limit(limit)
        if before is not None:
            SessionId(before)
        if profile_id is not None:
            ProfileId(profile_id)

        def read(db: sqlite3.Connection) -> tuple[SessionRecord, ...]:
            archive_filter = (
                "EXISTS (SELECT 1 FROM archived_sessions "
                "WHERE archived_sessions.session_id = sessions.session_id)"
            )
            if not archived:
                archive_filter = "NOT " + archive_filter
            predicates = [archive_filter]
            values: list[str | int] = []
            if profile_id is not None:
                predicates.append("profile_id = ?")
                values.append(profile_id)
            if before is not None:
                profile = "" if profile_id is None else " AND profile_id = ?"
                predicates.append(
                    "(updated_at, session_id) < (SELECT updated_at, session_id FROM sessions"
                    f" WHERE session_id = ?{profile} AND {archive_filter})"
                )
                values.append(before)
                if profile_id is not None:
                    values.append(profile_id)
            where = "WHERE " + " AND ".join(predicates) if predicates else ""
            rows = db.execute(
                f"""SELECT {_SESSION_COLUMNS} FROM sessions {where}
                ORDER BY updated_at DESC, session_id DESC LIMIT ?""",
                (*values, limit),
            )
            return tuple(SessionRecord(*row) for row in rows)

        return await self._run(read)

    async def set_archived(self, session_id: str, profile_id: str, *, archived: bool) -> bool:
        SessionId(session_id)
        ProfileId(profile_id)

        def write(db: sqlite3.Connection) -> bool:
            db.execute("BEGIN IMMEDIATE")
            if (
                db.execute(
                    "SELECT 1 FROM sessions WHERE session_id = ? AND profile_id = ?",
                    (session_id, profile_id),
                ).fetchone()
                is None
            ):
                return False
            if archived:
                db.execute("INSERT OR IGNORE INTO archived_sessions VALUES (?)", (session_id,))
            else:
                db.execute("DELETE FROM archived_sessions WHERE session_id = ?", (session_id,))
            return True

        return await self._run(write)

    async def delete_session(self, session_id: str) -> bool:
        SessionId(session_id)
        return await self._run(
            lambda db: (
                db.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,)).rowcount == 1
            )
        )

    async def observe(self, observation: Observation) -> None:
        _validate_observation(observation)

        def write(db: sqlite3.Connection) -> None:
            db.execute(
                """INSERT INTO events
                    (kind, session_id, run_id, status, journal_version, journal_sequence, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(run_id, journal_version, journal_sequence, kind) DO NOTHING""",
                (
                    observation.kind,
                    observation.session_id,
                    observation.run_id,
                    observation.status,
                    observation.journal_version,
                    observation.journal_sequence,
                    timestamp(),
                ),
            )

        await self._run(write)

    async def read_events(
        self, *, run_id: str, after_id: int, limit: int
    ) -> tuple[ServiceEvent, ...]:
        RunId(run_id)
        if type(after_id) is not int or not 0 <= after_id <= _MAX_ID:
            raise ValueError("Invalid event cursor")
        _limit(limit)

        def read(db: sqlite3.Connection) -> tuple[ServiceEvent, ...]:
            rows = db.execute(
                f"""SELECT {_EVENT_COLUMNS} FROM events WHERE run_id = ? AND event_id > ?
                ORDER BY event_id LIMIT ?""",
                (run_id, after_id, limit),
            )
            return tuple(ServiceEvent(*row) for row in rows)

        return await self._run(read)


_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE sessions (
    session_id TEXT PRIMARY KEY NOT NULL,
    profile_id TEXT NOT NULL,
    title TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX sessions_order ON sessions(updated_at DESC, session_id DESC);
CREATE TABLE events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    session_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    status TEXT NOT NULL,
    journal_version INTEGER NOT NULL,
    journal_sequence INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(run_id, journal_version, journal_sequence, kind)
);
CREATE INDEX events_cursor ON events(run_id, event_id);
PRAGMA user_version = 1;
COMMIT;
"""

_ARCHIVE_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE archived_sessions (
    session_id TEXT PRIMARY KEY NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE
);
PRAGMA user_version = 2;
COMMIT;
"""
