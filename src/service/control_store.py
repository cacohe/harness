from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TypeVar

from src.adapters.tools.workspace_paths import WorkspacePaths
from src.application.observability import Observation
from src.core.execution.commands import _check_child_id
from src.core.ids import ProfileId, RunId, SessionId
from src.core.tools.approval import validate_approval_binding
from src.core.tools.policy import PolicyEffect
from src.service.config import WorkspaceConfig
from src.service.permissions import (
    OperationClass,
    PermissionAudit,
    PermissionLifetime,
    PermissionRule,
    PolicyTarget,
)

_T = TypeVar("_T")
_MAX_ID = (1 << 63) - 1
_MAX_PERMISSION_RULES = 10_000
_SESSION_COLUMNS = "session_id, profile_id, title, created_at, updated_at, workspace_id, pinned"
_EVENT_COLUMNS = (
    "event_id, kind, session_id, run_id, status, journal_version, journal_sequence, created_at"
)
_RULE_COLUMNS = (
    "rule_id, profile_id, effect, lifetime, session_id, tool_name, operation, "
    "workspace_id, resource, command_family, command_digest, created_at"
)
_AUDIT_COLUMNS = (
    "audit_id, profile_id, session_id, run_id, tool_call_id, effect, operation, "
    "tool_name, workspace_id, rule_id, resource_name, command_family, category, created_at, "
    "argument_digest"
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
    workspace_id: str | None = None
    pinned: bool = False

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
        if self.workspace_id is not None:
            validate_approval_binding("workspace", self.workspace_id)
        if type(self.pinned) is not bool:
            raise ValueError("Invalid session pin")


def _session_record(row: tuple[Any, ...]) -> SessionRecord:
    return SessionRecord(row[0], row[1], row[2], row[3], row[4], row[5], bool(row[6]))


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
            elif version not in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12):
                raise ControlStoreError
            if version < 2:
                db.executescript(_ARCHIVE_SCHEMA)
            if version < 3:
                db.executescript(_PERMISSION_SCHEMA)
            if version < 4:
                db.executescript(_COMMAND_DIGEST_SCHEMA)
            if version < 5:
                db.executescript(_WORKSPACE_SCHEMA)
            if version < 6:
                db.executescript(_MODEL_BINDING_SCHEMA)
            if version < 7:
                db.executescript(_PENDING_KEYRING_SCHEMA)
            if version < 8:
                columns = {
                    row[1] for row in db.execute("PRAGMA table_info(pending_keyring_deletions)")
                }
                db.execute("BEGIN IMMEDIATE")
                if "owner_config_path" not in columns:
                    db.execute(
                        "ALTER TABLE pending_keyring_deletions ADD COLUMN owner_config_path TEXT"
                    )
                if "owner_profile_id" not in columns:
                    db.execute(
                        "ALTER TABLE pending_keyring_deletions ADD COLUMN owner_profile_id TEXT"
                    )
                db.execute("PRAGMA user_version = 8")
            if version < 9:
                audit_columns = {
                    row[1] for row in db.execute("PRAGMA table_info(permission_audit)")
                }
                if not db.in_transaction:
                    db.execute("BEGIN IMMEDIATE")
                if "argument_digest" not in audit_columns:
                    db.execute("ALTER TABLE permission_audit ADD COLUMN argument_digest TEXT")
                db.execute("PRAGMA user_version = 9")
            if version < 10:
                session_columns = {row[1] for row in db.execute("PRAGMA table_info(sessions)")}
                if "workspace_id" not in session_columns:
                    db.execute("ALTER TABLE sessions ADD COLUMN workspace_id TEXT")
                if "pinned" not in session_columns:
                    db.execute("ALTER TABLE sessions ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
                db.execute("PRAGMA user_version = 10")
            if version < 11:
                db.executescript(_WORKSPACE_HISTORY_SCHEMA)
            if version < 12:
                db.executescript(_WORKSPACE_OVERRIDE_SCHEMA)
            db.execute(f"SELECT {_SESSION_COLUMNS} FROM sessions LIMIT 0")
            db.execute(f"SELECT {_EVENT_COLUMNS} FROM events LIMIT 0")
            db.execute(f"SELECT {_RULE_COLUMNS} FROM permission_rules LIMIT 0")
            db.execute(f"SELECT {_AUDIT_COLUMNS} FROM permission_audit LIMIT 0")
            db.execute("SELECT profile_id, workspace_id, root FROM workspace_grants LIMIT 0")
            db.execute("SELECT profile_id, workspace_id, root FROM workspace_grant_history LIMIT 0")
            db.execute("SELECT profile_id FROM workspace_grant_overrides LIMIT 0")
            db.execute(
                "SELECT run_id, model, api_base, credential_ref FROM run_model_bindings LIMIT 0"
            )
            db.execute(
                "SELECT credential_ref, owner_config_path, owner_profile_id "
                "FROM pending_keyring_deletions LIMIT 0"
            )

        async with self._lock:
            if not self._opened:
                await asyncio.to_thread(self._transaction, initialize)
                self._opened = True

    async def close(self) -> None:
        async with self._lock:
            self._opened = False

    async def list_workspace_grants(self, profile_id: str) -> tuple[WorkspaceConfig, ...]:
        ProfileId(profile_id)

        def read(db: sqlite3.Connection) -> tuple[WorkspaceConfig, ...]:
            rows = db.execute(
                "SELECT workspace_id, root FROM workspace_grants WHERE profile_id=? "
                "ORDER BY workspace_id",
                (profile_id,),
            ).fetchall()
            return tuple(WorkspaceConfig(identifier, Path(root)) for identifier, root in rows)

        return await self._run(read)

    async def workspace_id_for_root(self, profile_id: str, root: Path) -> str | None:
        ProfileId(profile_id)
        canonical = str(root.resolve(strict=True))

        def read(db: sqlite3.Connection) -> str | None:
            row = db.execute(
                "SELECT workspace_id FROM workspace_grant_history WHERE profile_id=? AND root=?",
                (profile_id, canonical),
            ).fetchone()
            return None if row is None else str(row[0])

        return await self._run(read)

    async def has_workspace_grant_override(self, profile_id: str) -> bool:
        ProfileId(profile_id)
        return await self._run(
            lambda db: (
                db.execute(
                    "SELECT 1 FROM workspace_grant_overrides WHERE profile_id=?", (profile_id,)
                ).fetchone()
                is not None
            )
        )

    async def replace_workspace_grants(
        self,
        profile_id: str,
        grants: tuple[WorkspaceConfig, ...],
        *,
        revoke_ids: tuple[str, ...] = (),
        retired: WorkspaceConfig | None = None,
    ) -> None:
        ProfileId(profile_id)
        if type(revoke_ids) is not tuple:
            raise ValueError("Invalid revoked projects")
        for identifier in revoke_ids:
            validate_approval_binding("workspace", identifier)
        if retired is not None and type(retired) is not WorkspaceConfig:
            raise ValueError("Invalid retired project")
        if type(grants) is not tuple or any(type(item) is not WorkspaceConfig for item in grants):
            raise ValueError("Invalid workspace grants")
        identifiers = [item.workspace_id for item in grants]
        try:
            roots = [str(WorkspacePaths(item).root) for item in grants]
        except OSError:
            raise ValueError("Workspace folder is unavailable") from None
        if len(set(identifiers)) != len(identifiers) or len(set(roots)) != len(roots):
            raise ValueError("Duplicate workspace grant")

        def write(db: sqlite3.Connection) -> None:
            db.execute(
                "INSERT OR IGNORE INTO workspace_grant_overrides (profile_id) VALUES (?)",
                (profile_id,),
            )
            if retired is not None:
                db.execute(
                    "INSERT INTO workspace_grant_history (profile_id, workspace_id, root) "
                    "VALUES (?, ?, ?) ON CONFLICT(profile_id, root) DO NOTHING",
                    (profile_id, retired.workspace_id, str(retired.root)),
                )
            existing = {
                row[0]
                for row in db.execute(
                    "SELECT workspace_id FROM workspace_grants WHERE profile_id=?", (profile_id,)
                )
            }
            for item, root in zip(grants, roots):
                db.execute(
                    "INSERT INTO workspace_grant_history (profile_id, workspace_id, root) "
                    "VALUES (?, ?, ?) ON CONFLICT(profile_id, root) DO NOTHING",
                    (profile_id, item.workspace_id, root),
                )
                row = db.execute(
                    "SELECT workspace_id FROM workspace_grant_history WHERE profile_id=? AND root=?",
                    (profile_id, root),
                ).fetchone()
                if row != (item.workspace_id,):
                    raise ValueError("Project identity conflicts with retained grant")
            removed = existing - set(identifiers) | set(revoke_ids)
            for workspace_id in removed:
                db.execute(
                    "UPDATE permission_rules SET revoked_at=? WHERE profile_id=? "
                    "AND workspace_id=? AND revoked_at IS NULL",
                    (timestamp(), profile_id, workspace_id),
                )
            db.execute("DELETE FROM workspace_grants WHERE profile_id=?", (profile_id,))
            db.executemany(
                "INSERT INTO workspace_grants (profile_id, workspace_id, root) VALUES (?, ?, ?)",
                ((profile_id, item.workspace_id, root) for item, root in zip(grants, roots)),
            )

        await self._run(write)

    async def upsert_session(self, record: SessionRecord) -> SessionRecord:
        def write(db: sqlite3.Connection) -> SessionRecord:
            row = db.execute(
                f"""INSERT INTO sessions ({_SESSION_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    title = excluded.title, updated_at = excluded.updated_at,
                    workspace_id = excluded.workspace_id, pinned = excluded.pinned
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
                    record.workspace_id,
                    record.pinned,
                ),
            ).fetchone()
            if row is None:
                raise ControlStoreError
            return _session_record(row)

        return await self._run(write)

    async def record_submission(
        self, record: SessionRecord, message: str, at: str
    ) -> SessionRecord:
        title = record.title
        if not title:
            # Keep printable Unicode, whitespace boundaries and emoji/language joiners.
            visible = "".join(
                c if c.isprintable() or c in ("\u200c", "\u200d") else " " for c in message
            )
            text = " ".join(visible.split())
            # 64 Unicode code points fit the session title's 256-byte UTF-8 limit.
            title = text if len(text) <= 64 else text[:63].rstrip() + "…"

        def write(db: sqlite3.Connection) -> SessionRecord:
            row = db.execute(
                f"""UPDATE sessions SET title = COALESCE(NULLIF(title, ''), ?),
                    updated_at = MAX(updated_at, ?)
                WHERE session_id = ? AND profile_id = ? RETURNING {_SESSION_COLUMNS}""",
                (title or None, at, record.session_id, record.profile_id),
            ).fetchone()
            if row is None:
                raise ControlStoreError
            return _session_record(row)

        return await self._run(write)

    async def update_session(
        self,
        session_id: str,
        profile_id: str,
        *,
        title: str | None = None,
        pinned: bool | None = None,
        workspace_id: str | None = None,
    ) -> SessionRecord | None:
        SessionId(session_id)
        ProfileId(profile_id)
        if title is not None and (not title.strip() or len(title.encode("utf-8")) > 256):
            raise ValueError("Invalid session title")
        if pinned is not None and type(pinned) is not bool:
            raise ValueError("Invalid session pin")
        if workspace_id is not None:
            validate_approval_binding("workspace", workspace_id)

        def write(db: sqlite3.Connection) -> SessionRecord | None:
            row = db.execute(
                f"""UPDATE sessions SET title=COALESCE(?, title), pinned=COALESCE(?, pinned),
                    workspace_id=COALESCE(?, workspace_id), updated_at=MAX(updated_at, ?)
                WHERE session_id=? AND profile_id=?
                    AND (? IS NULL OR workspace_id IS NULL)
                RETURNING {_SESSION_COLUMNS}""",
                (title, pinned, workspace_id, timestamp(), session_id, profile_id, workspace_id),
            ).fetchone()
            return None if row is None else _session_record(row)

        return await self._run(write)

    async def get_session(
        self, session_id: str, *, include_archived: bool = False
    ) -> SessionRecord | None:
        SessionId(session_id)
        if type(include_archived) is not bool:
            raise ValueError("Invalid archived session lookup")

        def read(db: sqlite3.Connection) -> SessionRecord | None:
            archive_filter = ""
            if not include_archived:
                archive_filter = """
                AND NOT EXISTS (
                    SELECT 1 FROM archived_sessions WHERE archived_sessions.session_id = sessions.session_id
                )"""
            row = db.execute(
                f"SELECT {_SESSION_COLUMNS} FROM sessions WHERE session_id = ?{archive_filter}",
                (session_id,),
            ).fetchone()
            return None if row is None else _session_record(row)

        return await self._run(read)

    async def list_sessions(
        self,
        *,
        limit: int,
        before: str | None = None,
        profile_id: str | None = None,
        archived: bool = False,
        q: str | None = None,
        workspace_id: str | None = None,
        matching_workspace_ids: tuple[str, ...] = (),
        sort: str = "recent",
    ) -> tuple[SessionRecord, ...]:
        _limit(limit)
        if before is not None:
            SessionId(before)
        if profile_id is not None:
            ProfileId(profile_id)
        if q is not None and (not q.strip() or len(q.encode("utf-8")) > 256):
            raise ValueError("Invalid session search")
        if workspace_id is not None:
            validate_approval_binding("workspace", workspace_id)
        for matching_id in matching_workspace_ids:
            validate_approval_binding("workspace", matching_id)
        if sort not in {"recent", "title"}:
            raise ValueError("Invalid session sort")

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
            if q is not None:
                matches_project = (
                    " OR workspace_id IN (" + ", ".join("?" for _ in matching_workspace_ids) + ")"
                    if matching_workspace_ids
                    else ""
                )
                predicates.append(
                    "(instr(lower(COALESCE(title, '')), lower(?)) > 0" + matches_project + ")"
                )
                values.append(q)
                values.extend(matching_workspace_ids)
            if workspace_id is not None:
                predicates.append("workspace_id = ?")
                values.append(workspace_id)
            if before is not None:
                cursor = db.execute(
                    "SELECT pinned, title, updated_at FROM sessions WHERE session_id=?"
                    + (" AND profile_id=?" if profile_id is not None else ""),
                    (before, profile_id) if profile_id is not None else (before,),
                ).fetchone()
                if cursor is None:
                    raise ValueError("Invalid session cursor")
                pinned, title, updated_at = cursor
                if sort == "recent":
                    predicates.append(
                        "(pinned < ? OR (pinned = ? AND (updated_at, session_id) < (?, ?)))"
                    )
                    values.extend((pinned, pinned, updated_at, before))
                else:
                    predicates.append(
                        "(pinned < ? OR (pinned = ? AND (lower(COALESCE(title, '')), session_id) > (?, ?)))"
                    )
                    values.extend((pinned, pinned, (title or "").lower(), before))
            where = "WHERE " + " AND ".join(predicates) if predicates else ""
            ordering = (
                "pinned DESC, updated_at DESC, session_id DESC"
                if sort == "recent"
                else "pinned DESC, lower(COALESCE(title, '')) ASC, session_id ASC"
            )
            rows = db.execute(
                f"""SELECT {_SESSION_COLUMNS} FROM sessions {where}
                ORDER BY {ordering} LIMIT ?""",
                (*values, limit),
            )
            return tuple(_session_record(row) for row in rows)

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

    async def is_archived(self, session_id: str, profile_id: str) -> bool:
        SessionId(session_id)
        ProfileId(profile_id)
        return await self._run(
            lambda db: (
                db.execute(
                    "SELECT 1 FROM archived_sessions JOIN sessions USING (session_id) WHERE session_id = ? AND profile_id = ?",
                    (session_id, profile_id),
                ).fetchone()
                is not None
            )
        )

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

    async def add_rule(self, rule: PermissionRule) -> PermissionRule:
        if type(rule) is not PermissionRule:
            raise ValueError("Invalid permission rule")

        def write(db: sqlite3.Connection) -> PermissionRule:
            row = db.execute(
                f"""INSERT INTO permission_rules ({_RULE_COLUMNS}, revoked_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                RETURNING {_RULE_COLUMNS}""",
                _rule_values(rule),
            ).fetchone()
            if row is None:
                raise ControlStoreError
            return _permission_rule(row)

        return await self._run(write)

    async def list_rules(
        self, profile_id: str, *, limit: int, before: str | None = None
    ) -> tuple[PermissionRule, ...]:
        ProfileId(profile_id)
        _limit(limit)
        if before is not None:
            _opaque(before)

        def read(db: sqlite3.Connection) -> tuple[PermissionRule, ...]:
            cursor = ""
            values: list[str | int] = [profile_id]
            if before is not None:
                cursor = """AND (created_at, rule_id) < (
                    SELECT created_at, rule_id FROM permission_rules
                    WHERE rule_id = ? AND profile_id = ?
                )"""
                values.extend((before, profile_id))
            rows = db.execute(
                f"""SELECT {_RULE_COLUMNS} FROM permission_rules
                WHERE profile_id = ? AND revoked_at IS NULL {cursor}
                ORDER BY created_at DESC, rule_id DESC LIMIT ?""",
                (*values, limit),
            )
            return tuple(_permission_rule(row) for row in rows)

        return await self._run(read)

    async def revoke_rule(self, rule_id: str, profile_id: str) -> bool:
        _opaque(rule_id)
        ProfileId(profile_id)
        return await self._run(
            lambda db: (
                db.execute(
                    """UPDATE permission_rules SET revoked_at = ?
                WHERE rule_id = ? AND profile_id = ? AND revoked_at IS NULL""",
                    (timestamp(), rule_id, profile_id),
                ).rowcount
                == 1
            )
        )

    async def match_rules(
        self, profile_id: str, session_id: str, target: PolicyTarget
    ) -> tuple[PermissionRule, ...]:
        ProfileId(profile_id)
        SessionId(session_id)
        if type(target) is not PolicyTarget:
            raise ValueError("Invalid policy target")

        def read(db: sqlite3.Connection) -> tuple[PermissionRule, ...]:
            return _matching_rules(db, profile_id, session_id, target)

        return await self._run(read)

    async def resolve_rule(
        self, profile_id: str, session_id: str, target: PolicyTarget
    ) -> PermissionRule | None:
        ProfileId(profile_id)
        SessionId(session_id)
        if type(target) is not PolicyTarget:
            raise ValueError("Invalid policy target")

        def resolve(db: sqlite3.Connection) -> PermissionRule | None:
            db.execute("BEGIN IMMEDIATE")
            matches = _matching_rules(db, profile_id, session_id, target)
            if not matches:
                return None
            selected = matches[0]
            if selected.lifetime is PermissionLifetime.ONCE:
                changed = db.execute(
                    """UPDATE permission_rules SET revoked_at = ?
                    WHERE rule_id = ? AND revoked_at IS NULL""",
                    (timestamp(), selected.rule_id),
                ).rowcount
                if changed != 1:
                    raise ControlStoreError
            return selected

        return await self._run(resolve)

    async def append_audit(self, audit: PermissionAudit) -> None:
        if type(audit) is not PermissionAudit:
            raise ValueError("Invalid permission audit")

        def write(db: sqlite3.Connection) -> None:
            db.execute(
                f"""INSERT INTO permission_audit ({_AUDIT_COLUMNS})
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                _audit_values(audit),
            )

        await self._run(write)

    async def find_permission_decision(
        self, profile_id: str, session_id: str, run_id: str, tool_call_id: str
    ) -> PermissionAudit | None:
        ProfileId(profile_id)
        SessionId(session_id)
        RunId(run_id)
        _opaque(tool_call_id)

        def read(db: sqlite3.Connection) -> PermissionAudit | None:
            row = db.execute(
                f"""SELECT {_AUDIT_COLUMNS} FROM permission_audit
                WHERE profile_id = ? AND session_id = ? AND run_id = ?
                    AND tool_call_id = ? AND category = 'decision'
                ORDER BY created_at DESC, audit_id DESC LIMIT 1""",
                (profile_id, session_id, run_id, tool_call_id),
            ).fetchone()
            return None if row is None else _permission_audit(row)

        return await self._run(read)

    async def rule_allows_bound_call(self, rule_id: str, profile_id: str) -> bool:
        _opaque(rule_id)
        ProfileId(profile_id)

        def read(db: sqlite3.Connection) -> bool:
            row = db.execute(
                f"""SELECT {_RULE_COLUMNS}, revoked_at FROM permission_rules
                WHERE rule_id = ? AND profile_id = ?""",
                (rule_id, profile_id),
            ).fetchone()
            if row is None:
                return False
            selected = _permission_rule(row[:-1])
            revoked_at = row[-1]
            if revoked_at is not None:
                _validate_timestamp(revoked_at)
            return selected.lifetime is PermissionLifetime.ONCE or revoked_at is None

        return await self._run(read)

    async def list_audit(
        self, profile_id: str, *, limit: int, before: str | None = None
    ) -> tuple[PermissionAudit, ...]:
        ProfileId(profile_id)
        _limit(limit)
        if before is not None:
            _opaque(before)

        def read(db: sqlite3.Connection) -> tuple[PermissionAudit, ...]:
            cursor = ""
            values: list[str | int] = [profile_id]
            if before is not None:
                cursor = """AND (created_at, audit_id) < (
                    SELECT created_at, audit_id FROM permission_audit
                    WHERE audit_id = ? AND profile_id = ?
                )"""
                values.extend((before, profile_id))
            rows = db.execute(
                f"""SELECT {_AUDIT_COLUMNS} FROM permission_audit
                WHERE profile_id = ? {cursor}
                ORDER BY created_at DESC, audit_id DESC LIMIT ?""",
                (*values, limit),
            )
            return tuple(_permission_audit(row) for row in rows)

        return await self._run(read)


def _opaque(value: str) -> None:
    try:
        _check_child_id(value)
    except Exception:
        raise ValueError("Invalid opaque ID") from None


def _rule_values(rule: PermissionRule) -> tuple[object, ...]:
    target = rule.target
    return (
        rule.rule_id,
        rule.profile_id,
        rule.effect.value,
        rule.lifetime.value,
        rule.session_id,
        target.tool_name,
        target.operation.value,
        target.workspace_id,
        target.resource,
        target.command_family,
        target.command_digest,
        rule.created_at,
    )


def _permission_rule(row: tuple[Any, ...]) -> PermissionRule:
    try:
        target = PolicyTarget(
            row[5],
            OperationClass(row[6]),
            row[7],
            resource=row[8],
            command_family=row[9],
            command_digest=row[10],
        )
        return PermissionRule(
            row[0],
            row[1],
            PolicyEffect(row[2]),
            PermissionLifetime(row[3]),
            target,
            row[11],
            session_id=row[4],
        )
    except (IndexError, TypeError, ValueError):
        raise ControlStoreError from None


def _matching_rules(
    db: sqlite3.Connection, profile_id: str, session_id: str, target: PolicyTarget
) -> tuple[PermissionRule, ...]:
    malformed = db.execute(
        """SELECT 1 FROM permission_rules
        WHERE profile_id = ? AND revoked_at IS NULL AND (
            (resource IS NOT NULL AND (
                resource = '' OR resource LIKE '/%' OR instr(resource, '\\') > 0
                OR resource = '..' OR resource LIKE '../%' OR resource LIKE '%/../%'
            ))
            OR (command_family IS NOT NULL AND (
                command_family = '' OR length(command_family) > 128
            ))
            OR (command_digest IS NOT NULL AND (
                length(command_digest) != 64
                OR command_digest != lower(command_digest)
                OR command_digest GLOB '*[^0-9a-f]*'
            ))
            OR (operation = 'command' AND command_digest IS NULL)
            OR (operation = 'command' AND command_family IS NULL)
            OR (operation != 'command' AND (
                command_family IS NOT NULL OR command_digest IS NOT NULL
            ))
        ) LIMIT 1""",
        (profile_id,),
    ).fetchone()
    if malformed is not None:
        raise ControlStoreError
    rows = tuple(
        db.execute(
            f"""SELECT {_RULE_COLUMNS} FROM permission_rules
            WHERE profile_id = ? AND revoked_at IS NULL
                AND tool_name = ? AND operation = ? AND workspace_id = ?
                AND resource IS ? AND command_family IS ? AND command_digest IS ?
                AND (session_id IS NULL OR session_id = ?)
            ORDER BY CASE effect WHEN 'deny' THEN 0 ELSE 1 END,
                created_at DESC, rowid DESC LIMIT ?""",
            (
                profile_id,
                target.tool_name,
                target.operation.value,
                target.workspace_id,
                target.resource,
                target.command_family,
                target.command_digest,
                session_id,
                _MAX_PERMISSION_RULES + 1,
            ),
        )
    )
    if len(rows) > _MAX_PERMISSION_RULES:
        raise ControlStoreError
    return tuple(_permission_rule(row) for row in rows)


def _audit_values(audit: PermissionAudit) -> tuple[object, ...]:
    return (
        audit.audit_id,
        audit.profile_id,
        audit.session_id,
        audit.run_id,
        audit.tool_call_id,
        audit.effect.value,
        audit.operation.value,
        audit.tool_name,
        audit.workspace_id,
        audit.rule_id,
        audit.resource_name,
        audit.command_family,
        audit.category,
        audit.created_at,
        audit.argument_digest,
    )


def _permission_audit(row: tuple[Any, ...]) -> PermissionAudit:
    try:
        return PermissionAudit(
            row[0],
            row[1],
            row[2],
            row[3],
            row[4],
            PolicyEffect(row[5]),
            OperationClass(row[6]),
            row[7],
            row[8],
            row[13],
            rule_id=row[9],
            resource_name=row[10],
            command_family=row[11],
            category=row[12],
            argument_digest=row[14],
        )
    except (IndexError, TypeError, ValueError):
        raise ControlStoreError from None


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

_PERMISSION_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE permission_rules (
    rule_id TEXT PRIMARY KEY NOT NULL,
    profile_id TEXT NOT NULL,
    effect TEXT NOT NULL CHECK(effect IN ('allow', 'deny')),
    lifetime TEXT NOT NULL CHECK(lifetime IN ('once', 'session', 'always')),
    session_id TEXT,
    tool_name TEXT NOT NULL,
    operation TEXT NOT NULL CHECK(operation IN ('read', 'write', 'command', 'unclassified')),
    workspace_id TEXT NOT NULL,
    resource TEXT,
    command_family TEXT,
    created_at TEXT NOT NULL,
    revoked_at TEXT,
    CHECK((lifetime = 'always' AND session_id IS NULL)
        OR (lifetime != 'always' AND session_id IS NOT NULL))
);
CREATE INDEX permission_rules_match ON permission_rules(
    profile_id, tool_name, operation, workspace_id, resource, command_family, revoked_at
);
CREATE INDEX permission_rules_order ON permission_rules(
    profile_id, created_at DESC, rule_id DESC
);
CREATE TABLE permission_audit (
    audit_id TEXT PRIMARY KEY NOT NULL,
    profile_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    tool_call_id TEXT NOT NULL,
    effect TEXT NOT NULL CHECK(effect IN ('allow', 'ask', 'deny')),
    operation TEXT NOT NULL CHECK(operation IN ('read', 'write', 'command', 'unclassified')),
    tool_name TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    rule_id TEXT,
    resource_name TEXT,
    command_family TEXT,
    category TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX permission_audit_order ON permission_audit(
    profile_id, created_at DESC, audit_id DESC
);
PRAGMA user_version = 3;
COMMIT;
"""

_COMMAND_DIGEST_SCHEMA = """
BEGIN IMMEDIATE;
ALTER TABLE permission_rules ADD COLUMN command_digest TEXT;
UPDATE permission_rules
SET revoked_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE operation = 'command' AND revoked_at IS NULL;
DROP INDEX permission_rules_match;
CREATE INDEX permission_rules_match ON permission_rules(
    profile_id, tool_name, operation, workspace_id, resource,
    command_family, command_digest, revoked_at
);
PRAGMA user_version = 4;
COMMIT;
"""

_WORKSPACE_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS workspace_grants (
    profile_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    root TEXT NOT NULL,
    PRIMARY KEY(profile_id, workspace_id),
    UNIQUE(profile_id, root)
);
PRAGMA user_version = 5;
COMMIT;
"""

_WORKSPACE_HISTORY_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS workspace_grant_history (
    profile_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    root TEXT NOT NULL,
    PRIMARY KEY(profile_id, root),
    UNIQUE(profile_id, workspace_id)
);
INSERT OR IGNORE INTO workspace_grant_history (profile_id, workspace_id, root)
SELECT profile_id, workspace_id, root FROM workspace_grants;
PRAGMA user_version = 11;
COMMIT;
"""

_WORKSPACE_OVERRIDE_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS workspace_grant_overrides (
    profile_id TEXT PRIMARY KEY
);
PRAGMA user_version = 12;
COMMIT;
"""

_MODEL_BINDING_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS run_model_bindings (
    run_id TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    api_base TEXT NOT NULL,
    credential_ref TEXT
) STRICT;
PRAGMA user_version = 6;
COMMIT;
"""

_PENDING_KEYRING_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS pending_keyring_deletions (
    credential_ref TEXT PRIMARY KEY
) STRICT;
PRAGMA user_version = 7;
COMMIT;
"""
