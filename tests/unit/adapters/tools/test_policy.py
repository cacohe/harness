import asyncio
import logging

from src.adapters.tools.policy import PolicyToolGateway
from src.core.artifacts.contracts import InlineContent
from src.core.execution.commands import ToolCallRequest
from src.core.ids import ProfileId, RunId, SessionId
from src.core.tools.contracts import (
    ToolApproval,
    ToolRequest,
    ToolResult,
    ToolResultStatus,
)
from src.core.tools.policy import PolicyEffect, ToolPolicyInput
from src.service.control_store import SQLiteControlStore
from src.service.permissions import (
    OperationClass,
    PermissionLifetime,
    PermissionRule,
    PersistentPermissionPolicy,
    PolicyTarget,
)

AT = "2026-11-28T00:00:00Z"


class Delegate:
    def __init__(self):
        self.requests = []

    async def execute(self, request):
        self.requests.append(request)
        return ToolResult(
            ToolResultStatus.SUCCESS,
            inline_content=InlineContent({"ok": True}, "application/json"),
            execution_key=request.idempotency_key,
        )


def policy_input(arguments='{"path":"note.txt","sha256_before":"missing","patch":"x"}'):
    return ToolPolicyInput(
        ProfileId("profile"),
        SessionId("session"),
        RunId("run"),
        "call",
        "apply_patch",
        arguments,
        "apply-patch",
        "workspace",
    )


def request(*, approved=False):
    value = policy_input()
    call = ToolCallRequest(
        value.tool_call_id,
        value.name,
        value.arguments_json,
        requires_approval=approved,
        approval_scope=value.approval_scope,
        workspace_id=value.workspace_id,
    )
    return ToolRequest.from_call(
        call,
        run_id=value.run_id,
        session_id=value.session_id,
        step_id="step",
        approval=ToolApproval.APPROVED if approved else ToolApproval.NOT_REQUIRED,
    )


def allow_rule(identifier="allow"):
    return PermissionRule(
        identifier,
        "profile",
        PolicyEffect.ALLOW,
        PermissionLifetime.ALWAYS,
        PolicyTarget(
            "apply_patch",
            OperationClass.WRITE,
            "workspace",
            resource="note.txt",
        ),
        AT,
    )


def deny_rule(identifier="deny"):
    return PermissionRule(
        identifier,
        "profile",
        PolicyEffect.DENY,
        PermissionLifetime.ALWAYS,
        allow_rule().target,
        "2026-11-28T00:00:01Z",
    )


def test_revoked_persistent_allow_is_denied_before_delegate_or_claim(tmp_path):
    async def scenario():
        store = SQLiteControlStore(tmp_path / "control.db")
        await store.open()
        await store.add_rule(allow_rule())
        policy = PersistentPermissionPolicy(store, profile_id="profile")
        assert (await policy.decide(policy_input())).effect is PolicyEffect.ALLOW
        assert await store.revoke_rule("allow", "profile")
        delegate = Delegate()

        result = await PolicyToolGateway(policy, delegate).execute(request())

        assert result.status is ToolResultStatus.DENIED
        assert delegate.requests == []
        await store.close()

    asyncio.run(scenario())


def test_new_matching_deny_tightens_frozen_allow_before_dispatch(tmp_path):
    async def scenario():
        store = SQLiteControlStore(tmp_path / "control.db")
        await store.open()
        await store.add_rule(allow_rule())
        policy = PersistentPermissionPolicy(store, profile_id="profile")
        assert (await policy.decide(policy_input())).effect is PolicyEffect.ALLOW
        await store.add_rule(deny_rule())
        delegate = Delegate()

        result = await PolicyToolGateway(policy, delegate).execute(request())

        assert result.status is ToolResultStatus.DENIED
        assert delegate.requests == []
        await store.close()

    asyncio.run(scenario())


def test_approved_ask_executes_and_audits_redacted_outcome(tmp_path):
    async def scenario():
        store = SQLiteControlStore(tmp_path / "control.db")
        await store.open()
        policy = PersistentPermissionPolicy(store, profile_id="profile")
        assert (await policy.decide(policy_input())).effect is PolicyEffect.ASK
        delegate = Delegate()

        result = await PolicyToolGateway(policy, delegate).execute(request(approved=True))

        assert result.status is ToolResultStatus.SUCCESS
        assert len(delegate.requests) == 1
        assert delegate.requests[0].approval is ToolApproval.APPROVED
        audit = await store.list_audit("profile", limit=10)
        assert {item.category for item in audit} >= {
            "decision",
            "dispatch",
            "outcome.success",
        }
        assert "sha256_before" not in repr(audit)
        assert '"patch":"x"' not in repr(audit)
        await store.close()

    asyncio.run(scenario())


def test_unwritable_audit_fails_closed_before_delegate(tmp_path):
    async def scenario():
        store = SQLiteControlStore(tmp_path / "control.db")
        await store.open()
        policy = PersistentPermissionPolicy(store, profile_id="profile")
        assert (await policy.decide(policy_input())).effect is PolicyEffect.ASK
        await store.close()
        delegate = Delegate()

        result = await PolicyToolGateway(policy, delegate).execute(request(approved=True))

        assert result.status is ToolResultStatus.DENIED
        assert delegate.requests == []

    asyncio.run(scenario())


def test_outcome_audit_failure_preserves_completed_tool_result(tmp_path, monkeypatch, caplog):
    async def scenario():
        store = SQLiteControlStore(tmp_path / "control.db")
        await store.open()
        policy = PersistentPermissionPolicy(store, profile_id="profile")
        assert (await policy.decide(policy_input())).effect is PolicyEffect.ASK
        original = policy.audit_execution

        async def audit(request_value, target, effect, category):
            if category.startswith("outcome."):
                raise RuntimeError("private audit storage detail")
            await original(request_value, target, effect, category)

        monkeypatch.setattr(policy, "audit_execution", audit)
        delegate = Delegate()
        caplog.set_level(logging.ERROR)

        result = await PolicyToolGateway(policy, delegate).execute(request(approved=True))

        assert result.status is ToolResultStatus.SUCCESS
        assert result.inline_content == InlineContent({"ok": True}, "application/json")
        assert len(delegate.requests) == 1
        assert "Tool outcome audit write failed" in caplog.text
        assert "private audit storage detail" not in caplog.text
        assert '"patch":"x"' not in caplog.text
        await store.close()

    asyncio.run(scenario())


def test_cancellation_audit_failure_preserves_delegate_cancellation(tmp_path, monkeypatch):
    class CancelledDelegate:
        async def execute(self, _request):
            raise asyncio.CancelledError

    async def scenario():
        store = SQLiteControlStore(tmp_path / "control.db")
        await store.open()
        policy = PersistentPermissionPolicy(store, profile_id="profile")
        assert (await policy.decide(policy_input())).effect is PolicyEffect.ASK
        original = policy.audit_execution

        async def audit(request_value, target, effect, category):
            if category == "outcome.cancelled":
                raise RuntimeError("audit failed")
            await original(request_value, target, effect, category)

        monkeypatch.setattr(policy, "audit_execution", audit)
        with pytest.raises(asyncio.CancelledError):
            await PolicyToolGateway(policy, CancelledDelegate()).execute(request(approved=True))
        await store.close()

    import pytest

    asyncio.run(scenario())
