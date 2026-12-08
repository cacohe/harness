import json
from dataclasses import replace

from src.core.artifacts.contracts import ArtifactRef
from src.core.execution.commands import RunLimits
from src.core.execution.errors import RunErrorCode, RunFailure
from src.core.execution.state import RunState, RunStatus
from src.core.ids import ProfileId, RunId, SessionId, SubmissionId


def created_run():
    return RunState(
        RunId("run"),
        SessionId("session"),
        SubmissionId("submission"),
        ProfileId("default"),
        RunLimits(8, 30.0, 65536),
        0,
    )


def test_run_view_only_exposes_public_artifact_fields():
    from src.service.serialization import run_view

    ref = ArtifactRef(
        "sha256:" + "a" * 64,
        "text/plain",
        12,
        "b" * 64,
        name="result.txt",
        metadata={"label": "internal-metadata"},
    )
    view = run_view(
        replace(
            created_run(),
            version=1,
            status=RunStatus.COMPLETED,
            final_text="Done",
            final_artifacts=(ref,),
        )
    )
    assert view["status"] == "completed"
    assert view["final_text"] == "Done"
    assert view["final_artifacts"] == [
        {
            "artifact_id": ref.artifact_id,
            "media_type": "text/plain",
            "size_bytes": 12,
            "sha256": "b" * 64,
            "name": "result.txt",
        }
    ]
    assert "internal-metadata" not in json.dumps(view)


def test_run_view_omits_untrusted_failure_detail():
    from src.service.serialization import run_view

    state = replace(
        created_run(),
        version=1,
        status=RunStatus.FAILED,
        failure=RunFailure(RunErrorCode.MODEL_FAILED, "private failure /private/path"),
    )
    view = run_view(state)
    assert view["failure"] == {"code": "model_failed", "message": "Model request failed."}


def test_truncated_tool_batch_preserves_pending_approval():
    from src.core.execution.commands import ToolCallRequest
    from src.core.execution.state import ApprovalState, ModelCallState, StepState, ToolCallState
    from src.service.serialization import run_view

    request = ToolCallRequest(
        "first",
        "apply_patch",
        '{"path":"notes.txt"}',
        requires_approval=True,
        approval_scope="workspace",
        workspace_id="project",
    )
    previous = ToolCallState(request, True, ApprovalState(approved=False))
    pending = ToolCallState(replace(request, tool_call_id="pending"), True, ApprovalState())
    state = replace(
        created_run(),
        status=RunStatus.WAITING_APPROVAL,
        version=9,
        used_step_ids=frozenset({"step"}),
        used_tool_call_ids=frozenset({"first", "pending"}),
        current_step=StepState(
            "step",
            ModelCallState("model", "", (request, pending.request)),
            tool_calls=(previous, pending),
            next_tool_index=1,
        ),
    )
    view = run_view(state, limit=1)
    assert view["truncated"]
    assert [call["tool_call_id"] for call in view["tool_calls"]] == [view["pending_tool_call_id"]]


def test_external_tool_approval_identifies_provider_and_summarizes_arguments():
    from src.core.execution.commands import ToolCallRequest
    from src.core.execution.state import ApprovalState, ToolCallState
    from src.service.serialization import _tool_view

    mcp = ToolCallState(
        ToolCallRequest(
            "remote-call",
            "remote__echo",
            '{"token":"private-value","message":"hi"}',
            requires_approval=True,
            approval_scope="execute",
            workspace_id="mcp-" + "a" * 64,
        ),
        True,
        ApprovalState(),
    )
    mcp_view = _tool_view(mcp)
    assert mcp_view["name"] == "remote__echo"
    preview = mcp_view["approval_preview"]
    assert isinstance(preview, dict)
    assert preview["operation"] == "mcp"
    assert preview["provider"] == "remote"
    assert len(preview["arguments_sha256"]) == 64
    assert "private-value" not in json.dumps(mcp_view)

    docker = ToolCallState(
        ToolCallRequest(
            "docker-call",
            "docker_run",
            '{"command":"echo hello","cwd":"subdir"}',
            requires_approval=True,
            approval_scope="docker",
            workspace_id="project",
        ),
        True,
        ApprovalState(),
    )
    docker_view = _tool_view(docker)
    assert docker_view["approval_preview"]["operation"] == "docker"
    assert docker_view["approval_preview"]["command"] == "echo hello"
    assert docker_view["approval_preview"]["cwd"] == "subdir"
    secret_docker = _tool_view(
        replace(
            docker,
            request=replace(
                docker.request,
                arguments_json='{"command":"API_KEY=private-value echo hello","cwd":"subdir"}',
            ),
        )
    )
    assert "private-value" not in json.dumps(secret_docker)


def test_audit_view_exposes_digest_without_arguments():
    from src.core.tools.policy import PolicyEffect
    from src.service.permissions import OperationClass, PermissionAudit
    from src.service.serialization import audit_view

    view = audit_view(
        PermissionAudit(
            "audit",
            "default",
            "session",
            "run",
            "call",
            PolicyEffect.ASK,
            OperationClass.COMMAND,
            "remote__echo",
            "mcp-" + "a" * 64,
            "2026-12-08T00:00:00Z",
            argument_digest="b" * 64,
        )
    )
    assert view["argument_digest"] == "b" * 64
    assert "secret" not in json.dumps(view)
