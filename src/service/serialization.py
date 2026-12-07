from __future__ import annotations

import json
import re
from pathlib import PurePosixPath, PureWindowsPath

from src.core.artifacts.contracts import ArtifactRef
from src.core.execution.events import JsonValue
from src.core.execution.state import RunState, ToolCallState
from src.service.control_store import ServiceEvent, SessionRecord
from src.service.permissions import PermissionAudit, PermissionRule

_SAFE_TOOL_NAME = re.compile(r"[A-Za-z0-9_.-]{1,128}")


def artifact_view(ref: ArtifactRef) -> dict[str, JsonValue]:
    return {
        "artifact_id": ref.artifact_id,
        "media_type": ref.media_type,
        "size_bytes": ref.size_bytes,
        "sha256": ref.sha256,
        "name": ref.name,
    }


def _tool_view(call: ToolCallState) -> dict[str, JsonValue]:
    approval = call.approval
    return {
        "tool_call_id": call.tool_call_id,
        "name": safe_tool_name(call.request.name),
        "approval_scope": call.request.approval_scope,
        "workspace_id": call.request.workspace_id,
        "approval_preview": _approval_preview(call),
        "requires_approval": call.requires_approval,
        "approved": approval.approved if approval is not None else None,
        "settled": call.settled,
    }


def _approval_preview(call: ToolCallState) -> dict[str, JsonValue] | None:
    if not call.requires_approval:
        return None
    try:
        arguments = json.loads(call.request.arguments_json)
    except (TypeError, ValueError):
        return None
    if type(arguments) is not dict:
        return None
    name = call.request.name.rsplit("__", 1)[-1]
    if name == "apply_patch" and type(arguments.get("path")) is str:
        return {"operation": "write", "resource": arguments["path"]}
    if name == "run_command":
        argv = arguments.get("argv")
        if type(argv) is list and argv and type(argv[0]) is str:
            family = PureWindowsPath(argv[0]).name or PurePosixPath(argv[0]).name
            return {"operation": "command", "command_family": family.casefold()}
    return {"operation": "unclassified"}


def safe_tool_name(name: str) -> str:
    """Return a bounded display label without provider or server prefixes."""

    candidate = name.rsplit("__", 1)[-1]
    return candidate if _SAFE_TOOL_NAME.fullmatch(candidate) is not None else "tool"


def run_view(state: RunState, *, limit: int = 128) -> dict[str, JsonValue]:
    if type(limit) is not int or not 1 <= limit <= 1_024:
        raise ValueError("Invalid run projection limit")
    step = state.current_step
    calls = () if step is None else step.tool_calls
    current = None if step is None else step.tool_call
    pending = (
        current.tool_call_id
        if current is not None
        and current.approval is not None
        and current.approval.approved is None
        else None
    )
    visible_calls = calls[:limit]
    if pending is not None and current is not None and current not in visible_calls:
        visible_calls = (*visible_calls[:-1], current)
    failure = state.failure
    return {
        "run_id": state.run_id.value,
        "session_id": state.session_id.value,
        "submission_id": state.submission_id.value,
        "status": state.status.value,
        "terminal": state.status.terminal,
        "journal_version": state.journal_version,
        "journal_sequence": state.journal_sequence,
        "pending_tool_call_id": pending,
        "tool_calls": [_tool_view(call) for call in visible_calls],
        "final_text": state.final_text,
        "final_artifacts": [artifact_view(ref) for ref in state.final_artifacts[:limit]],
        "truncated": max(len(calls), len(state.final_artifacts)) > limit,
        "failure": None
        if failure is None
        else {
            "code": failure.code.value,
            "message": failure.message,
        },
    }


def event_view(event: ServiceEvent) -> dict[str, JsonValue]:
    return {
        "event_id": event.event_id,
        "kind": event.kind,
        "session_id": event.session_id,
        "run_id": event.run_id,
        "status": event.status,
        "journal_version": event.journal_version,
        "journal_sequence": event.journal_sequence,
        "created_at": event.created_at,
    }


def session_view(record: SessionRecord) -> dict[str, JsonValue]:
    return {
        "session_id": record.session_id,
        "profile_id": record.profile_id,
        "title": record.title,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }


def permission_view(rule: PermissionRule) -> dict[str, JsonValue]:
    target = rule.target
    return {
        "rule_id": rule.rule_id,
        "effect": rule.effect.value,
        "lifetime": rule.lifetime.value,
        "session_id": rule.session_id,
        "created_at": rule.created_at,
        "target": {
            "tool_name": target.tool_name,
            "operation": target.operation.value,
            "workspace_id": target.workspace_id,
            "resource": target.resource,
            "command_family": target.command_family,
        },
    }


def audit_view(audit: PermissionAudit) -> dict[str, JsonValue]:
    return {
        "audit_id": audit.audit_id,
        "session_id": audit.session_id,
        "run_id": audit.run_id,
        "tool_call_id": audit.tool_call_id,
        "effect": audit.effect.value,
        "operation": audit.operation.value,
        "tool_name": audit.tool_name,
        "workspace_id": audit.workspace_id,
        "rule_id": audit.rule_id,
        "resource_name": audit.resource_name,
        "command_family": audit.command_family,
        "category": audit.category,
        "created_at": audit.created_at,
    }
