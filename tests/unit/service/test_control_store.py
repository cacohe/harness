import asyncio
import sqlite3
from contextlib import closing

import pytest
from src.application.observability import Observation


def test_generated_title_handles_four_byte_text_and_control_characters(tmp_path):
    from src.service.control_store import SessionRecord, SQLiteControlStore

    async def scenario():
        stamp = "2026-11-28T00:00:00Z"
        store = SQLiteControlStore(tmp_path / "control.db")
        await store.open()
        try:
            record = await store.upsert_session(
                SessionRecord("session", "default", None, stamp, stamp)
            )
            title = "🌏" * 64
            result = await store.record_submission(record, "\x00" + title + "\u202e", stamp)
            assert result.title == title
            assert len(result.title.encode("utf-8")) == 256
        finally:
            await store.close()

    asyncio.run(scenario())


def test_session_project_and_pin_migrate_and_persist(tmp_path):
    from src.service.control_store import SessionRecord, SQLiteControlStore

    async def scenario():
        path = tmp_path / "control.db"
        stamp = "2026-11-28T00:00:00Z"
        store = SQLiteControlStore(path)
        await store.open()
        await store.upsert_session(SessionRecord("old", "default", "Old", stamp, stamp))
        await store.close()

        reopened = SQLiteControlStore(path)
        await reopened.open()
        old = await reopened.get_session("old")
        assert old is not None and old.workspace_id is None and old.pinned is False
        changed = await reopened.update_session(
            "old", "default", title="Renamed", pinned=True, workspace_id="project"
        )
        assert changed.title == "Renamed"
        assert changed.workspace_id == "project" and changed.pinned is True
        await reopened.close()

        again = SQLiteControlStore(path)
        await again.open()
        assert await again.get_session("old") == changed
        await again.close()

    asyncio.run(scenario())


def test_session_search_sort_and_cursor_cover_unloaded_rows(tmp_path):
    from src.service.control_store import SessionRecord, SQLiteControlStore

    async def scenario():
        store = SQLiteControlStore(tmp_path / "control.db")
        await store.open()
        try:
            for index in range(6):
                stamp = f"2026-11-28T00:00:0{index}Z"
                await store.upsert_session(
                    SessionRecord(
                        f"session-{index}",
                        "default",
                        f"Fix search {index}",
                        stamp,
                        stamp,
                        "alpha" if index % 2 else "beta",
                        index == 1,
                    )
                )
            first = await store.list_sessions(
                limit=2, profile_id="default", q="SEARCH", workspace_id="alpha"
            )
            assert [item.session_id for item in first] == ["session-1", "session-5"]
            second = await store.list_sessions(
                limit=2,
                profile_id="default",
                q="SEARCH",
                workspace_id="alpha",
                before=first[-1].session_id,
            )
            assert [item.session_id for item in second] == ["session-3"]
            alpha = await store.list_sessions(
                limit=3, profile_id="default", workspace_id="alpha", sort="title"
            )
            assert [item.session_id for item in alpha] == ["session-1", "session-3", "session-5"]
            by_project = await store.list_sessions(
                limit=3, profile_id="default", q="project name", matching_workspace_ids=("alpha",)
            )
            assert [item.session_id for item in by_project] == [
                "session-1",
                "session-5",
                "session-3",
            ]
            assert await store.list_sessions(limit=2, profile_id="other", q="search") == ()
        finally:
            await store.close()

    asyncio.run(scenario())


def test_control_store_migrates_existing_sessions_and_persists_archive(tmp_path):
    from src.service.control_store import SessionRecord, SQLiteControlStore

    async def scenario():
        path = tmp_path / "control.db"
        stamp = "2026-11-28T00:00:00Z"
        record = SessionRecord("old", "default", "Existing", stamp, stamp)
        store = SQLiteControlStore(path)
        await store.open()
        await store.upsert_session(record)
        await store.close()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DROP TABLE permission_audit")
            db.execute("DROP TABLE permission_rules")
            db.execute("DROP TABLE archived_sessions")
            db.execute("PRAGMA user_version = 1")
        await store.open()
        assert await store.get_session("old") == record
        assert not await store.set_archived("old", "other", archived=True)
        assert await store.set_archived("old", "default", archived=True)
        await store.close()

        reopened = SQLiteControlStore(path)
        await reopened.open()
        assert await reopened.get_session("old") is None
        assert await reopened.get_session("old", include_archived=True) == record
        assert await reopened.list_sessions(limit=1, archived=True) == (record,)
        assert await reopened.set_archived("old", "default", archived=False)
        assert await reopened.get_session("old") == record
        await reopened.close()

    asyncio.run(scenario())


def test_control_store_persists_sessions_and_exclusive_event_cursor(tmp_path):
    from src.service.control_store import SessionRecord, SQLiteControlStore

    async def scenario():
        path = tmp_path / "control.db"
        store = SQLiteControlStore(path)
        await store.open()
        old = SessionRecord("old", "default", None, "2026-11-28T00:00:00Z", "2026-11-28T00:00:00Z")
        new = SessionRecord("new", "default", "New", "2026-11-28T00:00:00Z", "2026-11-28T00:00:01Z")
        assert await store.upsert_session(old) == old
        assert await store.upsert_session(new) == new
        first = Observation("submission.accepted", "new", "run", "running", 1, 1)
        second = Observation("run.advanced", "new", "run", "completed", 2, 2)
        await store.observe(first)
        await store.observe(first)
        (event,) = await store.read_events(run_id="run", after_id=0, limit=10)
        await store.observe(second)
        await store.close()

        reopened = SQLiteControlStore(path)
        await reopened.open()
        assert await reopened.list_sessions(limit=1) == (new,)
        assert await reopened.list_sessions(limit=2, before=new.session_id) == (old,)
        a, b = await asyncio.gather(
            reopened.read_events(run_id="run", after_id=event.event_id, limit=10),
            reopened.read_events(run_id="run", after_id=event.event_id, limit=10),
        )
        assert a == b
        assert len(a) == 1 and a[0].status == "completed"
        assert await reopened.delete_session("old")
        assert not await reopened.delete_session("old")
        await reopened.close()

    asyncio.run(scenario())


def test_control_store_rejects_corrupt_rows_without_echoing_them(tmp_path):
    from src.service.control_store import ControlStoreError, SessionRecord, SQLiteControlStore

    async def scenario():
        path = tmp_path / "control.db"
        store = SQLiteControlStore(path)
        await store.open()
        at = "2026-11-28T00:00:00Z"
        await store.upsert_session(SessionRecord("old", "default", None, at, at))
        with sqlite3.connect(path) as db:
            db.execute("UPDATE sessions SET updated_at = ?", ("private-corrupt-value",))
        with pytest.raises(ControlStoreError) as error:
            await store.list_sessions(limit=1)
        assert "private-corrupt-value" not in str(error.value)
        assert str(path) not in str(error.value)
        await store.close()

    asyncio.run(scenario())


def test_control_store_migrates_version_two_to_permission_schema(tmp_path):
    from src.service.control_store import SQLiteControlStore

    async def scenario():
        path = tmp_path / "control.db"
        store = SQLiteControlStore(path)
        await store.open()
        await store.close()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DROP TABLE permission_audit")
            db.execute("DROP TABLE permission_rules")
            db.execute("PRAGMA user_version = 2")

        await store.open()
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("PRAGMA user_version").fetchone() == (12,)
            assert db.execute(
                "SELECT name FROM sqlite_master WHERE name = 'permission_rules'"
            ).fetchone() == ("permission_rules",)
            assert db.execute(
                "SELECT name FROM sqlite_master WHERE name = 'permission_audit'"
            ).fetchone() == ("permission_audit",)
        await store.close()

    asyncio.run(scenario())


def test_control_store_migrates_v3_command_rules_without_retaining_family_wide_authority(
    tmp_path,
):
    from src.service.control_store import SQLiteControlStore

    async def scenario():
        path = tmp_path / "control.db"
        store = SQLiteControlStore(path)
        await store.open()
        await store.close()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DROP INDEX permission_rules_match")
            db.execute("ALTER TABLE permission_rules DROP COLUMN command_digest")
            db.execute(
                """CREATE INDEX permission_rules_match ON permission_rules(
                    profile_id, tool_name, operation, workspace_id,
                    resource, command_family, revoked_at
                )"""
            )
            db.execute("PRAGMA user_version = 3")
            db.execute(
                """INSERT INTO permission_rules VALUES (
                    'legacy-command', 'default', 'allow', 'always', NULL,
                    'run_command', 'command', 'project', NULL, 'git',
                    '2026-11-28T00:00:00Z', NULL
                )"""
            )

        await store.open()
        assert await store.list_rules("default", limit=10) == ()
        await store.close()
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("PRAGMA user_version").fetchone() == (12,)
            columns = {row[1] for row in db.execute("PRAGMA table_info(permission_rules)")}
            assert "command_digest" in columns
            assert (
                db.execute(
                    "SELECT revoked_at FROM permission_rules WHERE rule_id = 'legacy-command'"
                ).fetchone()[0]
                is not None
            )

    asyncio.run(scenario())


def test_control_store_migrates_v6_without_losing_run_bindings(tmp_path):
    from src.service.control_store import SQLiteControlStore

    async def scenario():
        path = tmp_path / "control.db"
        store = SQLiteControlStore(path)
        await store.open()
        await store.close()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "INSERT INTO run_model_bindings (run_id, model, api_base, credential_ref) "
                "VALUES ('active-run', 'openai/old', '', 'env:OLD_KEY')"
            )
            db.execute("DROP TABLE pending_keyring_deletions")
            db.execute("PRAGMA user_version = 6")
        await store.open()
        await store.close()
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("PRAGMA user_version").fetchone() == (12,)
            assert db.execute(
                "SELECT model, credential_ref FROM run_model_bindings WHERE run_id='active-run'"
            ).fetchone() == ("openai/old", "env:OLD_KEY")
            assert (
                db.execute("SELECT credential_ref FROM pending_keyring_deletions").fetchall() == []
            )

    asyncio.run(scenario())


def test_control_store_keeps_v7_pending_credentials_unowned(tmp_path):
    from src.service.control_store import SQLiteControlStore

    async def scenario():
        path = tmp_path / "control.db"
        store = SQLiteControlStore(path)
        await store.open()
        await store.close()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("ALTER TABLE pending_keyring_deletions DROP COLUMN owner_config_path")
            db.execute("ALTER TABLE pending_keyring_deletions DROP COLUMN owner_profile_id")
            db.execute(
                "INSERT INTO pending_keyring_deletions (credential_ref) "
                "VALUES ('keyring:agent-harness.model/old')"
            )
            db.execute("PRAGMA user_version = 7")
        await store.open()
        await store.close()
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("PRAGMA user_version").fetchone() == (12,)
            assert db.execute(
                "SELECT credential_ref, owner_config_path, owner_profile_id "
                "FROM pending_keyring_deletions"
            ).fetchone() == ("keyring:agent-harness.model/old", None, None)

    asyncio.run(scenario())


def test_control_store_migrates_v8_audit_without_losing_history(tmp_path):
    from src.core.tools.policy import PolicyEffect
    from src.service.control_store import SQLiteControlStore
    from src.service.permissions import OperationClass, PermissionAudit

    async def scenario():
        path = tmp_path / "control.db"
        store = SQLiteControlStore(path)
        await store.open()
        await store.close()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("ALTER TABLE permission_audit DROP COLUMN argument_digest")
            db.execute("PRAGMA user_version = 8")
            db.execute(
                """INSERT INTO permission_audit (
                    audit_id, profile_id, session_id, run_id, tool_call_id, effect,
                    operation, tool_name, workspace_id, category, created_at
                ) VALUES ('old', 'default', 'session', 'run', 'call', 'ask',
                    'command', 'run_command', 'project', 'decision', '2026-11-28T00:00:00Z')"""
            )
        await store.open()
        old = (await store.list_audit("default", limit=10))[0]
        assert old.argument_digest is None
        await store.append_audit(
            PermissionAudit(
                "new",
                "default",
                "session",
                "run",
                "second",
                PolicyEffect.ALLOW,
                OperationClass.COMMAND,
                "docker_run",
                "project",
                "2026-12-08T00:00:00Z",
                argument_digest="a" * 64,
            )
        )
        audit = await store.list_audit("default", limit=10)
        assert {item.audit_id: item.argument_digest for item in audit} == {
            "new": "a" * 64,
            "old": None,
        }
        await store.close()
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("PRAGMA user_version").fetchone() == (12,)

    asyncio.run(scenario())
