import json

from src.core.context.contracts import ConversationInteraction, ConversationPage
from src.core.context.model import ModelMessage, ModelRole, ModelToolCall
from src.service.timeline import timeline_interaction_view, timeline_page_view


def test_message_interactions_expose_only_committed_display_text() -> None:
    user = ConversationInteraction(1, 1, (ModelMessage(ModelRole.USER, "hello"),))
    assistant = ConversationInteraction(
        2, 2, (ModelMessage(ModelRole.ASSISTANT, "committed answer"),)
    )

    assert timeline_interaction_view(user) == {
        "sequence_from": 1,
        "sequence_through": 1,
        "kind": "user_message",
        "text": "hello",
    }
    assert timeline_interaction_view(assistant) == {
        "sequence_from": 2,
        "sequence_through": 2,
        "kind": "assistant_message",
        "text": "committed answer",
    }


def test_tool_batch_projection_discards_arguments_inline_results_and_failure_detail() -> None:
    artifact_id = "sha256:" + "a" * 64
    calls = (
        ModelToolCall("inline", "read_file", '{"path":"SECRET-PATH"}'),
        ModelToolCall("external", "mcp__files__search", '{"environment":"SECRET-ENV"}'),
        ModelToolCall("denied", "apply_patch", '{"patch":"SECRET-PATCH"}'),
        ModelToolCall("failed", "run_command", '{"argv":["SECRET-COMMAND"]}'),
    )
    interaction = ConversationInteraction(
        3,
        7,
        (
            ModelMessage(ModelRole.ASSISTANT, "Checking the workspace.", calls),
            ModelMessage(
                ModelRole.TOOL,
                json.dumps({"tool_call_id": "inline", "result": "SECRET-INLINE"}),
                tool_call_id="inline",
            ),
            ModelMessage(
                ModelRole.TOOL,
                json.dumps(
                    {
                        "tool_call_id": "external",
                        "summary": "bounded result summary",
                        "artifacts": [artifact_id],
                    }
                ),
                tool_call_id="external",
            ),
            ModelMessage(
                ModelRole.TOOL,
                json.dumps({"tool_call_id": "denied", "status": "denied"}),
                tool_call_id="denied",
            ),
            ModelMessage(
                ModelRole.TOOL,
                json.dumps(
                    {
                        "tool_call_id": "failed",
                        "error": "tool_failed",
                        "detail": "SECRET-FAILURE-DETAIL",
                    }
                ),
                tool_call_id="failed",
            ),
        ),
    )

    view = timeline_interaction_view(interaction)

    assert view == {
        "sequence_from": 3,
        "sequence_through": 7,
        "kind": "tool_batch",
        "text": "Checking the workspace.",
        "tools": [
            {
                "tool_call_id": "inline",
                "name": "read_file",
                "status": "succeeded",
                "summary": None,
                "artifact_ids": [],
            },
            {
                "tool_call_id": "external",
                "name": "mcp__files__search",
                "status": "succeeded",
                "summary": "bounded result summary",
                "artifact_ids": [artifact_id],
            },
            {
                "tool_call_id": "denied",
                "name": "apply_patch",
                "status": "denied",
                "summary": None,
                "artifact_ids": [],
            },
            {
                "tool_call_id": "failed",
                "name": "run_command",
                "status": "failed",
                "summary": None,
                "artifact_ids": [],
            },
        ],
    }
    encoded = json.dumps(view)
    for secret in (
        "SECRET-PATH",
        "SECRET-ENV",
        "SECRET-PATCH",
        "SECRET-COMMAND",
        "SECRET-INLINE",
        "SECRET-FAILURE-DETAIL",
    ):
        assert secret not in encoded


def test_timeline_page_keeps_newest_first_interaction_boundaries() -> None:
    newest = ConversationInteraction(4, 4, (ModelMessage(ModelRole.ASSISTANT, "newest"),))
    older = ConversationInteraction(2, 2, (ModelMessage(ModelRole.USER, "older"),))

    assert timeline_page_view(ConversationPage((newest, older), 2)) == {
        "interactions": [
            {
                "sequence_from": 4,
                "sequence_through": 4,
                "kind": "assistant_message",
                "text": "newest",
            },
            {
                "sequence_from": 2,
                "sequence_through": 2,
                "kind": "user_message",
                "text": "older",
            },
        ],
        "next_before_sequence": 2,
    }
