import asyncio
import json
from dataclasses import replace
from unittest.mock import patch

from src.core.context.model import ModelResponse, ModelToolCall
from src.core.tools.policy import PolicyEffect
from src.service.config import LocalServiceConfig, ServicePaths, WorkspaceConfig
from src.service.permissions import (
    OperationClass,
    PermissionLifetime,
    PermissionRule,
    PolicyTarget,
)


def test_service_restart_reopens_existing_session_and_replays_submission(tmp_path):
    from src.service.composition import ServiceDependencies, create_local_service

    class Model:
        calls = 0

        async def complete(self, request):
            self.calls += 1
            assert any(message.content == "hello" for message in request.messages)
            return ModelResponse("answer")

    async def scenario():
        config = LocalServiceConfig(
            ServicePaths(
                tmp_path / "runs.db",
                tmp_path / "tools.db",
                tmp_path / "control.db",
                tmp_path / "artifacts",
            ),
            model="test/model",
        )
        model = Model()
        deps = ServiceDependencies(model=model)
        service = await create_local_service(config, deps)
        try:
            session = await service.create_session(title="first")
            run = await service.submit(session.session_id, "hello", "submission")
            assert run.final_text == "answer"
        finally:
            await service.close()

        service = await create_local_service(config, deps)
        try:
            records = await service.list_sessions(limit=1)
            assert len(records) == 1 and records[0].session_id == session.session_id
            assert records[0].title == "first"
            assert await service.current_run(session.session_id) == run
            assert await service.submit(session.session_id, "hello", "submission") == run
            assert model.calls == 1
            events = await service.store.read_events(run_id=run.run_id.value, after_id=0, limit=20)
            assert events[0].kind == "submission.accepted"
            assert events[-1].status == "completed"

            from src.service.control_store import ControlStoreError

            # A title write failure must not interrupt the model run. The next
            # list also repairs records written by versions without auto-titles.
            latest = await service.store.get_session(session.session_id)
            assert latest is not None
            await service.store.upsert_session(replace(latest, title=None))
            with patch.object(service.store, "record_submission", side_effect=ControlStoreError):
                assert (
                    await service.submit(session.session_id, "hello", "another")
                ).final_text == "answer"
            recovered = await service.list_sessions(limit=1)
            assert recovered[0].title == "hello"
            assert (await service.store.get_session(session.session_id)).title == "hello"
        finally:
            await service.close()

    asyncio.run(scenario())


def test_service_composes_persistent_policy_and_workspace_tools_across_restart(tmp_path):
    from src.service.composition import ServiceDependencies, create_local_service

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "note.txt").write_text("hello", encoding="utf-8")

    class Model:
        calls = 0

        async def complete(self, request):
            self.calls += 1
            names = {tool.name for tool in request.tools}
            assert {
                "project__file_read",
                "project__directory_list",
                "project__workspace_search",
                "project__apply_patch",
                "project__git_status",
                "project__run_command",
            } <= names
            if self.calls == 1:
                return ModelResponse(
                    tool_calls=(
                        ModelToolCall("read-call", "project__file_read", '{"path":"note.txt"}'),
                    )
                )
            return ModelResponse("done")

    async def scenario():
        config = LocalServiceConfig(
            ServicePaths(
                tmp_path / "runs.db",
                tmp_path / "tools.db",
                tmp_path / "control.db",
                tmp_path / "artifacts",
            ),
            model="test/model",
            workspaces=(WorkspaceConfig("project", workspace.resolve()),),
        )
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        try:
            session = await service.create_session()
            state = await service.submit(session.session_id, "read note", "submission")
            assert state.final_text == "done"
            first_audit = await service.store.list_audit("default", limit=10)
            assert any(item.tool_name == "project__file_read" for item in first_audit)
        finally:
            await service.close()

        reopened = await create_local_service(config, ServiceDependencies(model=Model()))
        try:
            audit = await reopened.store.list_audit("default", limit=10)
            assert audit == first_audit
        finally:
            await reopened.close()

    asyncio.run(scenario())


def test_remembered_write_dispatches_through_real_local_gateway(tmp_path):
    from src.service.composition import ServiceDependencies, create_local_service

    workspace = tmp_path / "workspace"
    workspace.mkdir()

    class Model:
        calls = 0

        async def complete(self, request):
            self.calls += 1
            if self.calls == 1:
                patch = "--- /dev/null\n+++ b/created.txt\n@@ -0,0 +1,1 @@\n+ok\n"
                arguments = json.dumps(
                    {"path": "created.txt", "sha256_before": "missing", "patch": patch},
                    separators=(",", ":"),
                )
                return ModelResponse(
                    tool_calls=(ModelToolCall("patch-call", "project__apply_patch", arguments),)
                )
            return ModelResponse("done")

    async def scenario():
        config = LocalServiceConfig(
            ServicePaths(
                tmp_path / "runs.db",
                tmp_path / "tools.db",
                tmp_path / "control.db",
                tmp_path / "artifacts",
            ),
            model="test/model",
            workspaces=(WorkspaceConfig("project", workspace.resolve()),),
        )
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        try:
            await service.store.add_rule(
                PermissionRule(
                    "remembered",
                    "default",
                    PolicyEffect.ALLOW,
                    PermissionLifetime.ALWAYS,
                    PolicyTarget(
                        "project__apply_patch",
                        OperationClass.WRITE,
                        "project",
                        resource="created.txt",
                    ),
                    "2026-11-29T00:00:00Z",
                )
            )
            session = await service.create_session()
            state = await service.submit(session.session_id, "create", "submission")
            assert state.final_text == "done"
            assert (workspace / "created.txt").read_text(encoding="utf-8") == "ok\n"
        finally:
            await service.close()

    asyncio.run(scenario())
