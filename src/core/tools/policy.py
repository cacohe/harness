from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Awaitable, Protocol

from src.core.execution.commands import ToolCallRequest
from src.core.ids import ProfileId, RunId, SessionId


class PolicyEffect(StrEnum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


@dataclass(frozen=True, slots=True)
class ToolPolicyInput:
    profile_id: ProfileId
    session_id: SessionId
    run_id: RunId
    tool_call_id: str
    name: str
    arguments_json: str
    approval_scope: str
    workspace_id: str

    def __post_init__(self) -> None:
        if (
            type(self.profile_id) is not ProfileId
            or type(self.session_id) is not SessionId
            or type(self.run_id) is not RunId
        ):
            raise ValueError("Tool policy input identities are invalid")
        try:
            call = ToolCallRequest(
                self.tool_call_id,
                self.name,
                self.arguments_json,
                requires_approval=False,
                approval_scope=self.approval_scope,
                workspace_id=self.workspace_id,
            )
        except Exception:
            raise ValueError("Tool policy input is invalid") from None
        object.__setattr__(self, "profile_id", ProfileId(self.profile_id.value))
        object.__setattr__(self, "session_id", SessionId(self.session_id.value))
        object.__setattr__(self, "run_id", RunId(self.run_id.value))
        object.__setattr__(self, "tool_call_id", call.tool_call_id)
        object.__setattr__(self, "name", call.name)
        object.__setattr__(self, "arguments_json", call.arguments_json)
        object.__setattr__(self, "approval_scope", call.approval_scope)
        object.__setattr__(self, "workspace_id", call.workspace_id)


@dataclass(frozen=True, slots=True)
class ToolPolicyDecision:
    effect: PolicyEffect

    def __post_init__(self) -> None:
        if type(self.effect) is not PolicyEffect:
            raise ValueError("Tool policy decision is invalid")


class ToolPolicy(Protocol):
    def decide(self, value: ToolPolicyInput) -> Awaitable[ToolPolicyDecision]: ...


def snapshot_policy_decision(value: object) -> ToolPolicyDecision:
    if type(value) is not ToolPolicyDecision:
        raise ValueError("Tool policy returned an invalid decision")
    try:
        return ToolPolicyDecision(object.__getattribute__(value, "effect"))
    except (AttributeError, TypeError, ValueError):
        raise ValueError("Tool policy returned an invalid decision") from None
