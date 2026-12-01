from __future__ import annotations

import json

from src.core.artifacts.validation import validate_artifact_id
from src.core.context.contracts import ConversationInteraction, ConversationPage
from src.core.context.model import ModelMessage, ModelRole
from src.core.execution.events import JsonValue
from src.service.serialization import safe_tool_name

_MAX_SUMMARY_BYTES = 4_096


def timeline_interaction_view(
    interaction: ConversationInteraction,
) -> dict[str, JsonValue]:
    base: dict[str, JsonValue] = {
        "sequence_from": interaction.sequence_from,
        "sequence_through": interaction.sequence_through,
    }
    first = interaction.messages[0]
    if len(interaction.messages) == 1:
        if first.role is ModelRole.USER:
            kind = "user_message"
        elif first.role is ModelRole.ASSISTANT and not first.tool_calls:
            kind = "assistant_message"
        else:
            raise ValueError("Timeline message interaction is unsupported")
        return {**base, "kind": kind, "text": first.content or ""}
    if first.role is not ModelRole.ASSISTANT or not first.tool_calls:
        raise ValueError("Timeline tool interaction is invalid")

    results = _tool_results(interaction.messages[1:])
    tools: list[JsonValue] = []
    for call in first.tool_calls:
        payload = results.get(call.tool_call_id)
        if payload is None:
            raise ValueError("Timeline tool result is missing")
        status, summary, artifact_ids = _safe_result(payload)
        tools.append(
            {
                "tool_call_id": call.tool_call_id,
                "name": safe_tool_name(call.name),
                "status": status,
                "summary": summary,
                "artifact_ids": artifact_ids,
            }
        )
    return {
        **base,
        "kind": "tool_batch",
        "text": first.content,
        "tools": tools,
    }


def timeline_page_view(page: ConversationPage) -> dict[str, JsonValue]:
    return {
        "interactions": [timeline_interaction_view(item) for item in page.interactions],
        "next_before_sequence": page.next_before_sequence,
    }


def _tool_results(messages: tuple[ModelMessage, ...]) -> dict[str, dict[str, object]]:
    results: dict[str, dict[str, object]] = {}
    for message in messages:
        if message.role is not ModelRole.TOOL or message.tool_call_id is None:
            raise ValueError("Timeline tool result is invalid")
        try:
            payload = json.loads(message.content or "")
        except (json.JSONDecodeError, RecursionError):
            raise ValueError("Timeline tool result is invalid") from None
        if (
            type(payload) is not dict
            or payload.get("tool_call_id") != message.tool_call_id
            or message.tool_call_id in results
        ):
            raise ValueError("Timeline tool result is invalid")
        results[message.tool_call_id] = payload
    return results


def _safe_result(payload: dict[str, object]) -> tuple[str, str | None, list[JsonValue]]:
    keys = set(payload)
    if keys == {"tool_call_id", "result"}:
        return "succeeded", None, []
    if keys == {"tool_call_id", "status"} and payload["status"] == "denied":
        return "denied", None, []
    if keys in ({"tool_call_id", "error"}, {"tool_call_id", "error", "detail"}):
        return "failed", None, []
    if keys != {"tool_call_id", "summary", "artifacts"}:
        raise ValueError("Timeline tool result envelope is unsupported")
    raw_summary = payload["summary"]
    artifacts = payload["artifacts"]
    if raw_summary is not None and type(raw_summary) is not str:
        raise ValueError("Timeline tool summary is invalid")
    if type(artifacts) is not list or len(artifacts) > 16:
        raise ValueError("Timeline tool artifacts are invalid")
    artifact_ids: list[JsonValue] = []
    for artifact_id in artifacts:
        if type(artifact_id) is not str:
            raise ValueError("Timeline tool artifact is invalid")
        try:
            validate_artifact_id(artifact_id)
        except ValueError:
            raise ValueError("Timeline tool artifact is invalid") from None
        artifact_ids.append(artifact_id)
    return "succeeded", _bounded_summary(raw_summary), artifact_ids


def _bounded_summary(value: str | None) -> str | None:
    if value is None:
        return None
    encoded = value.encode("utf-8")
    if len(encoded) <= _MAX_SUMMARY_BYTES:
        return value
    return encoded[:_MAX_SUMMARY_BYTES].decode("utf-8", errors="ignore")
