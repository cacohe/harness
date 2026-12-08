from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import PurePosixPath, PureWindowsPath
from typing import Protocol
from uuid import uuid4

from src.core.execution.commands import ToolCallRequest, _check_child_id
from src.core.ids import ProfileId, RunId, SessionId
from src.core.tools.approval import validate_approval_binding
from src.core.tools.contracts import ToolApproval, ToolRequest
from src.core.tools.policy import PolicyEffect, ToolPolicyDecision, ToolPolicyInput

_COMMAND_FAMILY = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._+-]{0,127}")
_AUDIT_LABEL = re.compile(r"[a-z][a-z0-9._-]{0,63}")


class OperationClass(StrEnum):
    READ = "read"
    WRITE = "write"
    COMMAND = "command"
    UNCLASSIFIED = "unclassified"


class PermissionLifetime(StrEnum):
    ONCE = "once"
    SESSION = "session"
    ALWAYS = "always"


@dataclass(frozen=True, slots=True)
class PolicyTarget:
    tool_name: str
    operation: OperationClass
    workspace_id: str
    resource: str | None = None
    command_family: str | None = None
    command_digest: str | None = None

    def __post_init__(self) -> None:
        try:
            _check_child_id(self.tool_name)
            validate_approval_binding("policy", self.workspace_id)
        except Exception:
            raise ValueError("Permission target is invalid") from None
        if type(self.operation) is not OperationClass:
            raise ValueError("Permission target is invalid")
        if self.resource is not None and _relative_resource(self.resource) != self.resource:
            raise ValueError("Permission target is invalid")
        family = self.command_family
        digest = self.command_digest
        if family is not None and (
            type(family) is not str or not _COMMAND_FAMILY.fullmatch(family)
        ):
            raise ValueError("Permission target is invalid")
        if self.operation is OperationClass.COMMAND and (
            family is None or type(digest) is not str or not re.fullmatch(r"[0-9a-f]{64}", digest)
        ):
            raise ValueError("Command permission target requires an exact command digest")
        if self.operation is not OperationClass.COMMAND and (
            family is not None or digest is not None
        ):
            raise ValueError("Non-command target cannot carry command fields")


@dataclass(frozen=True, slots=True)
class PermissionRule:
    rule_id: str
    profile_id: str
    effect: PolicyEffect
    lifetime: PermissionLifetime
    target: PolicyTarget
    created_at: str
    session_id: str | None = None

    def __post_init__(self) -> None:
        try:
            _check_child_id(self.rule_id)
            ProfileId(self.profile_id)
            if self.session_id is not None:
                SessionId(self.session_id)
            _timestamp(self.created_at)
        except Exception:
            raise ValueError("Permission rule is invalid") from None
        if self.effect not in (PolicyEffect.ALLOW, PolicyEffect.DENY):
            raise ValueError("Permission rule is invalid")
        if type(self.lifetime) is not PermissionLifetime or type(self.target) is not PolicyTarget:
            raise ValueError("Permission rule is invalid")
        if (self.lifetime is PermissionLifetime.ALWAYS) != (self.session_id is None):
            raise ValueError("Permission rule lifetime and session do not match")


@dataclass(frozen=True, slots=True)
class PermissionAudit:
    audit_id: str
    profile_id: str
    session_id: str
    run_id: str
    tool_call_id: str
    effect: PolicyEffect
    operation: OperationClass
    tool_name: str
    workspace_id: str
    created_at: str
    rule_id: str | None = None
    resource_name: str | None = None
    command_family: str | None = None
    category: str = "decision"
    argument_digest: str | None = None

    def __post_init__(self) -> None:
        try:
            _check_child_id(self.audit_id)
            ProfileId(self.profile_id)
            SessionId(self.session_id)
            RunId(self.run_id)
            _check_child_id(self.tool_call_id)
            _check_child_id(self.tool_name)
            validate_approval_binding("audit", self.workspace_id)
            if self.rule_id is not None:
                _check_child_id(self.rule_id)
            _timestamp(self.created_at)
        except Exception:
            raise ValueError("Permission audit is invalid") from None
        if type(self.effect) is not PolicyEffect or type(self.operation) is not OperationClass:
            raise ValueError("Permission audit is invalid")
        if self.resource_name is not None and (
            type(self.resource_name) is not str
            or not self.resource_name
            or len(self.resource_name.encode("utf-8")) > 255
            or any(mark in self.resource_name for mark in ("/", "\\", "\0"))
        ):
            raise ValueError("Permission audit is invalid")
        if self.command_family is not None and not _COMMAND_FAMILY.fullmatch(self.command_family):
            raise ValueError("Permission audit is invalid")
        if self.argument_digest is not None and (
            self.operation is not OperationClass.COMMAND
            or type(self.argument_digest) is not str
            or re.fullmatch(r"[0-9a-f]{64}", self.argument_digest) is None
        ):
            raise ValueError("Permission audit is invalid")
        if type(self.category) is not str or not _AUDIT_LABEL.fullmatch(self.category):
            raise ValueError("Permission audit is invalid")


class PermissionStore(Protocol):
    async def add_rule(self, rule: PermissionRule) -> PermissionRule: ...

    async def resolve_rule(
        self, profile_id: str, session_id: str, target: PolicyTarget
    ) -> PermissionRule | None: ...

    async def append_audit(self, audit: PermissionAudit) -> None: ...

    async def match_rules(
        self, profile_id: str, session_id: str, target: PolicyTarget
    ) -> tuple[PermissionRule, ...]: ...

    async def find_permission_decision(
        self, profile_id: str, session_id: str, run_id: str, tool_call_id: str
    ) -> PermissionAudit | None: ...

    async def rule_allows_bound_call(self, rule_id: str, profile_id: str) -> bool: ...


class PersistentPermissionPolicy:
    def __init__(self, store: PermissionStore, *, profile_id: str | None = None) -> None:
        if not callable(getattr(store, "resolve_rule", None)) or not callable(
            getattr(store, "append_audit", None)
        ):
            raise ValueError("Permission store is invalid")
        if profile_id is not None:
            ProfileId(profile_id)
        self._store = store
        self._profile_id = profile_id

    async def decide(self, value: ToolPolicyInput) -> ToolPolicyDecision:
        if type(value) is not ToolPolicyInput:
            raise ValueError("Tool policy input is invalid")
        if self._profile_id is not None and value.profile_id.value != self._profile_id:
            return ToolPolicyDecision(PolicyEffect.DENY)
        category = "decision"
        try:
            selected = classify_policy_input(value)
        except ValueError:
            selected = PolicyTarget(
                value.name,
                OperationClass.UNCLASSIFIED,
                value.workspace_id,
            )
            rule = None
            effect = PolicyEffect.DENY
            category = "malformed"
        else:
            try:
                rule = await self._store.resolve_rule(
                    value.profile_id.value, value.session_id.value, selected
                )
            except Exception:
                rule = None
                effect = PolicyEffect.DENY
                category = "store_error"
            else:
                effect = rule.effect if rule is not None else _default_effect(selected.operation)
        audit = _audit(value, selected, effect, rule, category)
        try:
            await self._store.append_audit(audit)
        except Exception:
            return ToolPolicyDecision(PolicyEffect.DENY)
        return ToolPolicyDecision(effect)

    async def remember(
        self,
        request: ToolCallRequest,
        session_id: SessionId,
        run_id: RunId,
        effect: PolicyEffect,
        lifetime: PermissionLifetime,
    ) -> PermissionRule:
        return await self.persist_remembered(
            self.prepare_remembered(request, session_id, run_id, effect, lifetime)
        )

    def prepare_remembered(
        self,
        request: ToolCallRequest,
        session_id: SessionId,
        run_id: RunId,
        effect: PolicyEffect,
        lifetime: PermissionLifetime,
    ) -> PermissionRule:
        if (
            self._profile_id is None
            or type(request) is not ToolCallRequest
            or type(session_id) is not SessionId
            or type(run_id) is not RunId
            or effect not in (PolicyEffect.ALLOW, PolicyEffect.DENY)
            or lifetime not in (PermissionLifetime.SESSION, PermissionLifetime.ALWAYS)
        ):
            raise ValueError("Remembered permission is invalid")
        value = ToolPolicyInput(
            ProfileId(self._profile_id),
            session_id,
            run_id,
            request.tool_call_id,
            request.name,
            request.arguments_json,
            request.approval_scope,
            request.workspace_id,
        )
        return PermissionRule(
            uuid4().hex,
            self._profile_id,
            effect,
            lifetime,
            classify_policy_input(value),
            datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            session_id=None if lifetime is PermissionLifetime.ALWAYS else session_id.value,
        )

    async def persist_remembered(self, rule: PermissionRule) -> PermissionRule:
        if type(rule) is not PermissionRule or rule.profile_id != self._profile_id:
            raise ValueError("Remembered permission is invalid")
        return await self._store.add_rule(rule)

    async def revalidate(self, request: ToolRequest) -> tuple[PolicyEffect, PolicyTarget]:
        if type(request) is not ToolRequest or self._profile_id is None:
            raise ValueError("Bound permission policy is required")
        value = _request_input(self._profile_id, request)
        target = PolicyTarget(
            request.name,
            OperationClass.UNCLASSIFIED,
            request.workspace_id,
        )
        try:
            target = classify_policy_input(value)
            matches = await self._store.match_rules(
                self._profile_id, request.session_id.value, target
            )
            if any(rule.effect is PolicyEffect.DENY for rule in matches):
                return PolicyEffect.DENY, target
            decision = await self._store.find_permission_decision(
                self._profile_id,
                request.session_id.value,
                request.run_id.value,
                request.tool_call_id,
            )
            if decision is None:
                return PolicyEffect.DENY, target
            if request.approval is ToolApproval.APPROVED:
                return (
                    (PolicyEffect.ALLOW, target)
                    if decision.effect is PolicyEffect.ASK
                    else (PolicyEffect.DENY, target)
                )
            if (
                request.approval is not ToolApproval.NOT_REQUIRED
                or decision.effect is not PolicyEffect.ALLOW
            ):
                return PolicyEffect.DENY, target
            if decision.rule_id is not None and not await self._store.rule_allows_bound_call(
                decision.rule_id, self._profile_id
            ):
                return PolicyEffect.DENY, target
            return PolicyEffect.ALLOW, target
        except Exception:
            return PolicyEffect.DENY, target

    async def audit_execution(
        self,
        request: ToolRequest,
        target: PolicyTarget,
        effect: PolicyEffect,
        category: str,
    ) -> None:
        if type(request) is not ToolRequest or self._profile_id is None:
            raise ValueError("Bound permission policy is required")
        value = _request_input(self._profile_id, request)
        await self._store.append_audit(_audit(value, target, effect, None, category))


def classify_policy_input(value: ToolPolicyInput) -> PolicyTarget:
    try:
        arguments = json.loads(value.arguments_json)
    except (TypeError, ValueError):
        raise ValueError("Tool arguments are invalid") from None
    if type(arguments) is not dict:
        raise ValueError("Tool arguments are invalid")
    name = value.name
    base_name = name.rsplit("__", 1)[-1]
    if (name == "docker_run" and value.approval_scope == "docker") or (
        value.approval_scope == "execute" and value.workspace_id.startswith("mcp-") and "__" in name
    ):
        resource = None
        operation = OperationClass.COMMAND
        family = "docker" if name == "docker_run" else name.split("__", 1)[0].casefold()
        if not _COMMAND_FAMILY.fullmatch(family):
            raise ValueError("Command family is invalid")
        digest = arguments_digest(arguments)
    elif base_name in {"file_read", "directory_list"}:
        resource = _argument_resource(arguments, required=True)
        operation = OperationClass.READ
        family = None
        digest = None
    elif base_name == "workspace_search":
        resource = _argument_resource(arguments, required=False)
        operation = OperationClass.READ
        family = None
        digest = None
    elif base_name in {"git_status", "read_artifact", "load_skill"}:
        resource = None
        operation = OperationClass.READ
        family = None
        digest = None
    elif base_name == "apply_patch":
        resource = _argument_resource(arguments, required=True)
        operation = OperationClass.WRITE
        family = None
        digest = None
    elif base_name == "run_command":
        argv = arguments.get("argv")
        if (
            type(argv) is not list
            or not argv
            or len(argv) > 256
            or any(type(item) is not str or not item or "\0" in item for item in argv)
        ):
            raise ValueError("Command arguments are invalid")
        executable = argv[0]
        family = PureWindowsPath(executable).name or PurePosixPath(executable).name
        family = family.casefold()
        if not _COMMAND_FAMILY.fullmatch(family):
            raise ValueError("Command family is invalid")
        resource = None
        operation = OperationClass.COMMAND
        digest = arguments_digest(arguments)
    else:
        raise ValueError("Tool is unclassified")
    return PolicyTarget(name, operation, value.workspace_id, resource, family, digest)


def arguments_digest(arguments: dict[object, object]) -> str:
    """Hash the same canonical arguments used for command permission binding."""
    canonical = json.dumps(arguments, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _argument_resource(arguments: dict[object, object], *, required: bool) -> str | None:
    raw = arguments.get("path")
    if raw is None and not required:
        return None
    if type(raw) is not str:
        raise ValueError("Resource path is invalid")
    return _relative_resource(raw)


def _relative_resource(value: str) -> str:
    if type(value) is not str or not value or "\0" in value or "\\" in value:
        raise ValueError("Resource path is invalid")
    path = PurePosixPath(value)
    if value in {".", "./"}:
        return "."
    if (
        path.is_absolute()
        or ":" in path.parts[0]
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise ValueError("Resource path is invalid")
    canonical = unicodedata.normalize("NFC", path.as_posix())
    if len(canonical.encode("utf-8")) > 4_096:
        raise ValueError("Resource path is invalid")
    return canonical


def _default_effect(operation: OperationClass) -> PolicyEffect:
    if operation is OperationClass.READ:
        return PolicyEffect.ALLOW
    if operation in (OperationClass.WRITE, OperationClass.COMMAND):
        return PolicyEffect.ASK
    return PolicyEffect.DENY


def _audit(
    value: ToolPolicyInput,
    target: PolicyTarget,
    effect: PolicyEffect,
    rule: PermissionRule | None,
    category: str,
) -> PermissionAudit:
    resource = target.resource
    resource_name = (
        PurePosixPath(resource).name if resource is not None and resource != "." else None
    )
    return PermissionAudit(
        uuid4().hex,
        value.profile_id.value,
        value.session_id.value,
        value.run_id.value,
        value.tool_call_id,
        effect,
        target.operation,
        target.tool_name,
        target.workspace_id,
        datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        rule_id=None if rule is None else rule.rule_id,
        resource_name=resource_name,
        command_family=target.command_family,
        category=category,
        argument_digest=target.command_digest,
    )


def _request_input(profile_id: str, request: ToolRequest) -> ToolPolicyInput:
    return ToolPolicyInput(
        ProfileId(profile_id),
        request.session_id,
        request.run_id,
        request.tool_call_id,
        request.name,
        request.arguments_json,
        request.approval_scope,
        request.workspace_id,
    )


def _timestamp(value: str) -> None:
    if type(value) is not str or len(value) != 20 or not value.endswith("Z"):
        raise ValueError("Timestamp is invalid")
