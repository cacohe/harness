import asyncio
import sqlite3
from contextlib import closing

from src.core.ids import ProfileId, RunId, SessionId
from src.core.tools.policy import PolicyEffect, ToolPolicyInput
from src.service.control_store import SQLiteControlStore
from src.service.permissions import (
    OperationClass,
    PermissionLifetime,
    PermissionRule,
    PersistentPermissionPolicy,
    PolicyTarget,
    classify_policy_input,
)

AT = "2026-11-28T00:00:00Z"


def target(*, resource=None, command_family=None):
    return PolicyTarget(
        "run_command" if command_family else "file_read",
        OperationClass.COMMAND if command_family else OperationClass.READ,
        "workspace",
        resource=resource,
        command_family=command_family,
        command_digest="0" * 64 if command_family else None,
    )


def test_optional_tools_require_exact_argument_approval():
    for name, scope, workspace, family in (
        ("remote__echo", "execute", "mcp-" + "a" * 64, "remote"),
        ("remote__file_read", "execute", "mcp-" + "a" * 64, "remote"),
        ("remote__run_command", "execute", "mcp-" + "a" * 64, "remote"),
        ("docker_run", "docker", "project", "docker"),
    ):
        first = classify_policy_input(
            ToolPolicyInput(
                ProfileId("profile"),
                SessionId("session"),
                RunId("run"),
                "call",
                name,
                '{"command":"pwd"}',
                scope,
                workspace,
            )
        )
        other = classify_policy_input(
            ToolPolicyInput(
                ProfileId("profile"),
                SessionId("session"),
                RunId("run"),
                "call",
                name,
                '{"command":"whoami"}',
                scope,
                workspace,
            )
        )
        assert first.operation is OperationClass.COMMAND
        assert first.command_family == family
        assert first.command_digest != other.command_digest


def rule(
    identifier,
    effect,
    *,
    profile="profile",
    lifetime=PermissionLifetime.ALWAYS,
    session_id=None,
    selected=None,
    created_at=AT,
):
    return PermissionRule(
        identifier,
        profile,
        effect,
        lifetime,
        selected or target(resource="notes/today.md"),
        created_at,
        session_id=session_id,
    )


def test_rule_resolution_is_profile_scoped_and_deny_overrides_allow(tmp_path):
    async def scenario():
        store = SQLiteControlStore(tmp_path / "control.db")
        await store.open()
        selected = target(resource="notes/today.md")
        await store.add_rule(rule("allow", PolicyEffect.ALLOW, selected=selected))
        await store.add_rule(
            rule("other-profile", PolicyEffect.DENY, profile="other", selected=selected)
        )
        assert (await store.resolve_rule("profile", "session", selected)).rule_id == "allow"
        await store.add_rule(rule("deny", PolicyEffect.DENY, selected=selected))
        assert (await store.resolve_rule("profile", "session", selected)).rule_id == "deny"
        assert [item.rule_id for item in await store.list_rules("profile", limit=10)] == [
            "deny",
            "allow",
        ]
        assert [item.rule_id for item in await store.list_rules("other", limit=10)] == [
            "other-profile"
        ]
        await store.close()

    asyncio.run(scenario())


def test_newest_equally_specific_rule_wins_and_cursor_is_exclusive(tmp_path):
    async def scenario():
        store = SQLiteControlStore(tmp_path / "control.db")
        await store.open()
        selected = target(resource="notes/today.md")
        await store.add_rule(
            rule("old", PolicyEffect.ALLOW, selected=selected, created_at="2026-11-28T00:00:00Z")
        )
        await store.add_rule(
            rule("new", PolicyEffect.ALLOW, selected=selected, created_at="2026-11-28T00:00:01Z")
        )
        assert (await store.resolve_rule("profile", "session", selected)).rule_id == "new"
        (first,) = await store.list_rules("profile", limit=1)
        assert first.rule_id == "new"
        assert [
            item.rule_id
            for item in await store.list_rules("profile", limit=10, before=first.rule_id)
        ] == ["old"]
        await store.close()

    asyncio.run(scenario())


def test_once_rule_is_consumed_atomically_and_session_rule_is_isolated(tmp_path):
    async def scenario():
        store = SQLiteControlStore(tmp_path / "control.db")
        await store.open()
        selected = target(resource="notes/today.md")
        await store.add_rule(
            rule(
                "once",
                PolicyEffect.ALLOW,
                lifetime=PermissionLifetime.ONCE,
                session_id="session",
                selected=selected,
            )
        )
        resolved = await asyncio.gather(
            store.resolve_rule("profile", "session", selected),
            store.resolve_rule("profile", "session", selected),
        )
        assert sum(item is not None for item in resolved) == 1
        await store.add_rule(
            rule(
                "session-only",
                PolicyEffect.ALLOW,
                lifetime=PermissionLifetime.SESSION,
                session_id="session",
                selected=selected,
            )
        )
        assert await store.resolve_rule("profile", "different", selected) is None
        assert (await store.resolve_rule("profile", "session", selected)).rule_id == "session-only"
        await store.close()

    asyncio.run(scenario())


def test_revoke_is_profile_scoped_and_stops_matching(tmp_path):
    async def scenario():
        store = SQLiteControlStore(tmp_path / "control.db")
        await store.open()
        selected = target(resource="notes/today.md")
        await store.add_rule(rule("rule", PolicyEffect.ALLOW, selected=selected))
        assert not await store.revoke_rule("rule", "other")
        assert await store.revoke_rule("rule", "profile")
        assert not await store.revoke_rule("rule", "profile")
        assert await store.resolve_rule("profile", "session", selected) is None
        assert await store.list_rules("profile", limit=10) == ()
        await store.close()

    asyncio.run(scenario())


def test_policy_redacts_arguments_paths_content_and_environment_from_audit(tmp_path):
    async def scenario():
        store = SQLiteControlStore(tmp_path / "control.db")
        await store.open()
        policy = PersistentPermissionPolicy(store)
        secret = "token-super-secret"
        decision = await policy.decide(
            ToolPolicyInput(
                ProfileId("profile"),
                SessionId("session"),
                RunId("run"),
                "call",
                "run_command",
                '{"argv":["python","-c","print(\\"' + secret + '\\")"],'
                '"cwd":"private/project","env":{"API_TOKEN":"' + secret + '"}}',
                "command",
                "workspace",
            )
        )
        assert decision.effect is PolicyEffect.ASK
        (audit,) = await store.list_audit("profile", limit=10)
        rendered = repr(audit)
        assert audit.operation is OperationClass.COMMAND
        assert audit.command_family == "python"
        assert audit.argument_digest is not None and len(audit.argument_digest) == 64
        assert secret not in rendered
        assert "private/project" not in rendered
        assert "API_TOKEN" not in rendered
        await store.close()

    asyncio.run(scenario())


def test_policy_defaults_reads_to_allow_and_malformed_or_unclassified_calls_to_deny(tmp_path):
    async def scenario():
        store = SQLiteControlStore(tmp_path / "control.db")
        await store.open()
        policy = PersistentPermissionPolicy(store)

        def supplied(name, arguments):
            return ToolPolicyInput(
                ProfileId("profile"),
                SessionId("session"),
                RunId("run"),
                name + "-call",
                name,
                arguments,
                "read",
                "workspace",
            )

        assert (
            await policy.decide(supplied("file_read", '{"path":"notes/a.md"}'))
        ).effect is PolicyEffect.ALLOW
        assert (
            await policy.decide(supplied("directory_list", '{"path":"."}'))
        ).effect is PolicyEffect.ALLOW
        assert (
            await policy.decide(supplied("file_read", '{"path":"../secret"}'))
        ).effect is PolicyEffect.DENY
        assert (await policy.decide(supplied("custom_tool", "{}"))).effect is PolicyEffect.DENY
        await store.close()

    asyncio.run(scenario())


def _command_input(argv):
    return ToolPolicyInput(
        ProfileId("profile"),
        SessionId("session"),
        RunId("run"),
        "call",
        "run_command",
        __import__("json").dumps({"argv": argv}, separators=(",", ":")),
        "command",
        "workspace",
    )


def test_command_policy_target_binds_the_complete_argv():
    status = classify_policy_input(_command_input(["git", "status"]))
    clean = classify_policy_input(_command_input(["git", "clean", "-fd"]))
    other_cwd = classify_policy_input(
        ToolPolicyInput(
            ProfileId("profile"),
            SessionId("session"),
            RunId("run"),
            "call",
            "run_command",
            '{"argv":["git","status"],"cwd":"nested"}',
            "command",
            "workspace",
        )
    )
    other_env = classify_policy_input(
        ToolPolicyInput(
            ProfileId("profile"),
            SessionId("session"),
            RunId("run"),
            "call",
            "run_command",
            '{"argv":["git","status"],"env":{"NO_COLOR":"1"}}',
            "command",
            "workspace",
        )
    )

    assert status.command_family == clean.command_family == "git"
    assert (
        len(
            {
                status.command_digest,
                clean.command_digest,
                other_cwd.command_digest,
                other_env.command_digest,
            }
        )
        == 4
    )


def test_windows_file_policy_targets_do_not_merge_unicode_casefold_expansions():
    sharp_s = classify_policy_input(
        ToolPolicyInput(
            ProfileId("profile"),
            SessionId("session"),
            RunId("run"),
            "one",
            "file_read",
            '{"path":"Straße.txt"}',
            "read",
            "workspace",
        )
    )
    double_s = classify_policy_input(
        ToolPolicyInput(
            ProfileId("profile"),
            SessionId("session"),
            RunId("run"),
            "two",
            "file_read",
            '{"path":"Strasse.txt"}',
            "read",
            "workspace",
        )
    )

    assert sharp_s.resource != double_s.resource


def test_remembered_command_does_not_allow_other_argv_in_same_family(tmp_path):
    async def scenario():
        store = SQLiteControlStore(tmp_path / "control.db")
        await store.open()
        status = classify_policy_input(_command_input(["git", "status"]))
        await store.add_rule(rule("git-status", PolicyEffect.ALLOW, selected=status))
        policy = PersistentPermissionPolicy(store)

        assert (await policy.decide(_command_input(["git", "status"]))).effect is PolicyEffect.ALLOW
        assert (
            await policy.decide(_command_input(["git", "clean", "-fd"]))
        ).effect is PolicyEffect.ASK
        await store.close()

    asyncio.run(scenario())


def test_corrupt_rule_fails_closed_without_echoing_private_values(tmp_path):
    async def scenario():
        path = tmp_path / "control.db"
        store = SQLiteControlStore(path)
        await store.open()
        selected = target(resource="notes/today.md")
        await store.add_rule(rule("rule", PolicyEffect.ALLOW, selected=selected))
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("PRAGMA ignore_check_constraints = ON")
            db.execute(
                "UPDATE permission_rules SET resource = ? WHERE rule_id = ?",
                ("../private-corrupt-value", "rule"),
            )
        policy = PersistentPermissionPolicy(store)
        decision = await policy.decide(
            ToolPolicyInput(
                ProfileId("profile"),
                SessionId("session"),
                RunId("run"),
                "call",
                "file_read",
                '{"path":"notes/today.md"}',
                "read",
                "workspace",
            )
        )
        assert decision.effect is PolicyEffect.DENY
        assert "private-corrupt-value" not in repr(await store.list_audit("profile", limit=10))
        await store.close()

    asyncio.run(scenario())
