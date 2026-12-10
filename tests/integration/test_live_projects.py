import asyncio
import json

import pytest
from httpx import ASGITransport, AsyncClient
from src.application.runtime import RuntimeBusyError
from src.core.context.model import ModelResponse
from src.core.execution.commands import ToolCallRequest
from src.core.ids import RunId, SessionId
from src.core.tools.contracts import ToolApproval, ToolRequest, ToolResultStatus
from src.core.tools.policy import PolicyEffect
from src.service.composition import ServiceDependencies, create_local_service
from src.service.config import LocalServiceConfig, ServicePaths, WorkspaceConfig
from src.service.control_store import SQLiteControlStore
from src.service.permissions import (
    OperationClass,
    PermissionAudit,
    PermissionLifetime,
    PermissionRule,
    PolicyTarget,
)


def test_live_add_persists_and_exposes_stable_project_tools(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()

    class Model:
        async def complete(self, request):
            from src.core.context.model import ModelResponse

            assert any(tool.name.endswith("__file_read") for tool in request.tools)
            assert "first__file_read" not in {tool.name for tool in request.tools}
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
            workspaces=(WorkspaceConfig("first", first),),
        )
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        try:
            added = await service.add_project(second)
            assert added.workspace_id.startswith("folder-")
            assert await service.add_project(second) == added
            assert len(service.workspaces) == 2
            session = await service.create_session(workspace_id=added.workspace_id)
            assert (
                await service.submit(session.session_id, "hello", "submission")
            ).final_text == "done"
        finally:
            await service.close()

    asyncio.run(scenario())


def test_native_desktop_project_api_requires_both_secrets(tmp_path):
    from src.desktop.sessions import DesktopSessionManager
    from src.service.api import create_app
    from src.service.auth import LocalAuthenticator, MemoryTokenStore
    from src.service.composition import SystemClock

    project = tmp_path / "project"
    project.mkdir()
    ui = tmp_path / "ui"
    (ui / ".vite").mkdir(parents=True)
    (ui / "assets").mkdir()
    (ui / "index.html").write_text('<script src="/desktop/assets/app.js"></script>')
    (ui / "assets" / "app.js").write_text("export {};")
    (ui / ".vite" / "manifest.json").write_text(
        json.dumps({"index.html": {"file": "assets/app.js"}})
    )

    class Model:
        async def complete(self, request):
            return ModelResponse("done")

    async def scenario():
        paths = ServicePaths(
            tmp_path / "runs.db",
            tmp_path / "tools.db",
            tmp_path / "control.db",
            tmp_path / "artifacts",
        )
        service = await create_local_service(
            LocalServiceConfig(paths, "test/model", schema_version=1),
            ServiceDependencies(model=Model()),
        )
        sessions = DesktopSessionManager("default", SystemClock())
        keyring = MemoryTokenStore().load_or_create("default")
        auth = LocalAuthenticator(keyring, port=8765, desktop_sessions=sessions)
        app = create_app(
            service,
            auth,
            max_request_bytes=8192,
            max_list_items=128,
            desktop_ui_root=ui,
            native_control_secret="private-native-key",
        )
        desktop_token, _ = sessions.exchange(
            sessions.issue_bootstrap(), origin=auth.desktop_origin, port=8765
        )
        headers = {"Authorization": f"Bearer {desktop_token}", "Origin": auth.desktop_origin}
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                assert (
                    await client.post("/v1/projects", json={"root": str(project)}, headers=headers)
                ).status_code == 401
                assert (
                    await client.post(
                        "/v1/projects",
                        json={"root": str(project)},
                        headers={**headers, "X-Harness-Native-Control": "wrong"},
                    )
                ).status_code == 401
                assert (
                    await client.post(
                        "/v1/projects",
                        json={"root": str(project)},
                        headers={
                            "Authorization": f"Bearer {keyring}",
                            "X-Harness-Native-Control": "private-native-key",
                        },
                    )
                ).status_code == 401
                authorized = {**headers, "X-Harness-Native-Control": "private-native-key"}
                result = await client.post(
                    "/v1/projects", json={"root": str(project)}, headers=authorized
                )
                assert result.status_code == 200
                project_id = result.json()["workspace_id"]
                assert (await client.get("/v1/context", headers=headers)).json()["workspaces"][0][
                    "workspace_id"
                ] == project_id
                assert (
                    await client.delete(f"/v1/projects/{project_id}", headers=authorized)
                ).status_code == 204
                assert (await client.get("/v1/context", headers=headers)).json()["workspaces"] == []
        finally:
            await service.close()

    asyncio.run(scenario())


def test_old_unqualified_tool_call_keeps_its_project_after_add(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    (first / "note.txt").write_text("first", encoding="utf-8")
    (second / "note.txt").write_text("second", encoding="utf-8")

    class Model:
        async def complete(self, request):
            return ModelResponse("done")

    async def scenario():
        config = LocalServiceConfig(
            ServicePaths(
                tmp_path / "runs.db",
                tmp_path / "tools.db",
                tmp_path / "control.db",
                tmp_path / "artifacts",
            ),
            "test/model",
            workspaces=(WorkspaceConfig("first", first),),
        )
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        try:
            session = await service.create_session(workspace_id="first")
            added = await service.add_project(second)
            assert service._project_registry is not None
            await service.store.append_audit(
                PermissionAudit(
                    "decision-first",
                    "default",
                    session.session_id,
                    "run",
                    "read-call",
                    PolicyEffect.ALLOW,
                    OperationClass.READ,
                    "file_read",
                    "first",
                    "2026-12-10T00:00:00Z",
                    resource_name="note.txt",
                )
            )

            def call(workspace_id: str, step: str) -> ToolRequest:
                return ToolRequest.from_call(
                    ToolCallRequest(
                        "read-call",
                        "file_read",
                        '{"path":"note.txt"}',
                        requires_approval=False,
                        approval_scope="file-read",
                        workspace_id=workspace_id,
                    ),
                    run_id=RunId("run"),
                    session_id=SessionId(session.session_id),
                    step_id=step,
                    approval=ToolApproval.NOT_REQUIRED,
                )

            result = await service._project_registry.execute(call("first", "step-one"))
            assert result is not None and result.status is ToolResultStatus.SUCCESS
            assert result.inline_content is not None and "first" in str(result.inline_content.value)
            denied = await service._project_registry.execute(call(added.workspace_id, "step-two"))
            assert denied is not None and denied.status is ToolResultStatus.DENIED
        finally:
            await service.close()

    asyncio.run(scenario())


def test_remove_blocks_active_run_and_regrant_recovers_original_id(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    paths = ServicePaths(
        tmp_path / "runs.db", tmp_path / "tools.db", tmp_path / "control.db", tmp_path / "artifacts"
    )

    class Model:
        started = asyncio.Event()
        finish = asyncio.Event()

        async def complete(self, request):
            self.started.set()
            await self.finish.wait()
            return ModelResponse("done")

    async def scenario():
        store = SQLiteControlStore(paths.control_db)
        await store.open()
        await store.replace_workspace_grants("default", (WorkspaceConfig("human-name", project),))
        await store.close()
        model = Model()
        config = LocalServiceConfig(paths, "test/model", schema_version=1)
        service = await create_local_service(config, ServiceDependencies(model=model))
        try:
            await service.store.add_rule(
                PermissionRule(
                    "remembered-project",
                    "default",
                    PolicyEffect.ALLOW,
                    PermissionLifetime.ALWAYS,
                    PolicyTarget(
                        "human-name__apply_patch",
                        OperationClass.WRITE,
                        "human-name",
                        resource="note.txt",
                    ),
                    "2026-12-10T00:00:00Z",
                )
            )
            session = await service.create_session(workspace_id="human-name")
            pending = asyncio.create_task(service.submit(session.session_id, "work", "first"))
            await model.started.wait()
            with pytest.raises(RuntimeBusyError):
                await service.remove_project("human-name")
            assert len(service.workspaces) == 1
            model.finish.set()
            await pending
            await service.remove_project("human-name")
            assert not service.workspaces
            assert await service.store.list_rules("default", limit=10) == ()
            assert (await service.get_session(session.session_id)).workspace_id == "human-name"
            with pytest.raises(ValueError):
                await service.submit(session.session_id, "again", "second")
            restored = await service.add_project(project)
            assert restored.workspace_id == "human-name"
            assert await service.store.list_rules("default", limit=10) == ()
        finally:
            model.finish.set()
            await service.close()

    asyncio.run(scenario())
