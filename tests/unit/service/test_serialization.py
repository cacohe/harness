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
