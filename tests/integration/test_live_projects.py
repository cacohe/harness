import asyncio
import json
from dataclasses import replace
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient
from src.application.runtime import RuntimeBusyError
from src.core.context.model import ModelResponse, ModelToolCall
from src.core.execution.commands import ToolCallRequest
from src.core.ids import RunId, SessionId
from src.core.tools.contracts import ToolApproval, ToolRequest, ToolResultStatus
from src.core.tools.policy import PolicyEffect
from src.service.composition import ServiceDependencies, create_local_service
from src.service.config import LocalServiceConfig, ServicePaths, WorkspaceConfig
from src.service.control_store import ControlStoreError, SQLiteControlStore
from src.service.permissions import (
    OperationClass,
    PermissionAudit,
    PermissionLifetime,
    PermissionRule,
    PolicyTarget,
)
from src.service.project_registry import ProjectToolGateway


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
                protected = await client.post(
                    "/v1/projects", json={"root": str(tmp_path)}, headers=authorized
                )
                assert protected.status_code == 400
                assert protected.json() == {
                    "error": {
                        "code": "invalid_project",
                        "message": (
                            "Choose a specific project folder. This folder contains Harness "
                            "service data and cannot be added."
                        ),
                    }
                }
                missing = await client.post(
                    "/v1/projects", json={"root": str(project / "missing")}, headers=authorized
                )
                assert missing.status_code == 400
                assert missing.json() == {
                    "error": {
                        "code": "invalid_project",
                        "message": (
                            "Choose a project folder that exists and does not pass through a "
                            "symbolic link or junction."
                        ),
                    }
                }
                with patch.object(
                    service, "add_project", side_effect=ValueError("private implementation detail")
                ):
                    unknown = await client.post(
                        "/v1/projects", json={"root": str(project)}, headers=authorized
                    )
                assert unknown.status_code == 400
                assert unknown.json() == {
                    "error": {
                        "code": "invalid_project",
                        "message": "The selected folder could not be added.",
                    }
                }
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


def test_add_rejects_symlink_service_data_and_failed_persistence(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    link = tmp_path / "link"
    link.symlink_to(project, target_is_directory=True)
    parent = tmp_path / "parent"
    parent.mkdir()
    (parent / "nested").mkdir()
    parent_link = tmp_path / "parent-link"
    parent_link.symlink_to(parent, target_is_directory=True)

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
            schema_version=1,
        )
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        try:
            artifact_child = config.paths.artifact_root / "child"
            artifact_child.mkdir()
            (artifact_child / "internal.txt").write_text("private", encoding="utf-8")
            with pytest.raises(ValueError, match="service data"):
                await service.add_project(artifact_child)
            with pytest.raises(ValueError):
                await service.add_project(link)
            with pytest.raises(ValueError):
                await service.add_project(parent_link / "nested")
            with pytest.raises(ValueError):
                await service.add_project(tmp_path)
            with patch.object(
                service.store, "replace_workspace_grants", side_effect=ControlStoreError
            ):
                with pytest.raises(ControlStoreError):
                    await service.add_project(project)
            assert service.workspaces == ()
            assert await service.store.list_workspace_grants("default") == ()
        finally:
            await service.close()

    asyncio.run(scenario())


def test_legacy_config_live_grants_survive_restart_and_empty_removal(tmp_path):
    from src.desktop.settings import load_settings, save_settings

    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    config = LocalServiceConfig(
        ServicePaths(
            tmp_path / "runs.db",
            tmp_path / "tools.db",
            tmp_path / "control.db",
            tmp_path / "artifacts",
        ),
        "test/model",
        workspaces=(WorkspaceConfig("original-id", first),),
    )

    class Model:
        async def complete(self, request):
            return ModelResponse("done")

    async def scenario():
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        try:
            await service.add_project(second)
        finally:
            await service.close()
        advanced = load_settings(config)
        assert len(advanced.workspaces) == 2
        save_settings(
            config, replace(advanced, workspaces=(WorkspaceConfig("original-id", first),))
        )
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        try:
            assert service.workspaces == (WorkspaceConfig("original-id", first),)
            await service.remove_project("original-id")
        finally:
            await service.close()
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        try:
            assert service.workspaces == ()
            restored = await service.add_project(first)
            assert restored.workspace_id == "original-id"
        finally:
            await service.close()

    asyncio.run(scenario())


def test_cancelled_grant_write_finishes_before_snapshot_is_released(tmp_path):
    project = tmp_path / "project"
    project.mkdir()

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
            schema_version=1,
        )
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        entered = asyncio.Event()
        release = asyncio.Event()
        original = service.store.replace_workspace_grants

        async def delayed(*args, **kwargs):
            entered.set()
            await release.wait()
            return await original(*args, **kwargs)

        try:
            with patch.object(service.store, "replace_workspace_grants", side_effect=delayed):
                adding = asyncio.create_task(service.add_project(project))
                await entered.wait()
                adding.cancel()
                release.set()
                with pytest.raises(asyncio.CancelledError):
                    await adding
            assert service.workspaces == await service.store.list_workspace_grants("default")
            assert len(service.workspaces) == 1
        finally:
            release.set()
            await service.close()

    asyncio.run(scenario())


def test_long_or_dotted_project_id_uses_provider_safe_name_and_mcp_fallback(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    identifier = "team.project." + "x" * 80

    class Model:
        names = []

        async def complete(self, request):
            self.names = [tool.name for tool in request.tools]
            return ModelResponse("done")

    class Fallback:
        called = False

        async def execute(self, request):
            self.called = True
            from src.core.tools.contracts import ToolResult

            return ToolResult(ToolResultStatus.DENIED, execution_key=request.idempotency_key)

    async def scenario():
        config = LocalServiceConfig(
            ServicePaths(
                tmp_path / "runs.db",
                tmp_path / "tools.db",
                tmp_path / "control.db",
                tmp_path / "artifacts",
            ),
            "test/model",
            workspaces=(WorkspaceConfig(identifier, project),),
        )
        model = Model()
        service = await create_local_service(config, ServiceDependencies(model=model))
        try:
            session = await service.create_session(workspace_id=identifier)
            assert (await service.submit(session.session_id, "hello", "first")).final_text == "done"
            assert len(model.names) >= 6
            assert all(len(name) <= 64 and "." not in name for name in model.names), model.names
            assert service._project_registry is not None
            fallback = Fallback()
            gateway = ProjectToolGateway(service._project_registry, fallback)
            request = ToolRequest.from_call(
                ToolCallRequest(
                    "mcp-call",
                    "server__file_read",
                    "{}",
                    requires_approval=False,
                    approval_scope="execute",
                    workspace_id="mcp",
                ),
                run_id=RunId("run"),
                session_id=SessionId(session.session_id),
                step_id="step-mcp",
                approval=ToolApproval.NOT_REQUIRED,
            )
            await gateway.execute(request)
            assert fallback.called
        finally:
            await service.close()

    asyncio.run(scenario())


def test_remove_after_approval_cannot_restore_remembered_permission(tmp_path):
    project = tmp_path / "project"
    project.mkdir()

    class Model:
        calls = 0

        async def complete(self, request):
            self.calls += 1
            if self.calls == 1:
                return ModelResponse(
                    tool_calls=(
                        ModelToolCall(
                            "patch-call",
                            "project__apply_patch",
                            json.dumps(
                                {
                                    "path": "note.txt",
                                    "sha256_before": "missing",
                                    "patch": "--- /dev/null\n+++ b/note.txt\n@@ -0,0 +1,1 @@\n+ok\n",
                                }
                            ),
                        ),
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
            "test/model",
            workspaces=(WorkspaceConfig("project", project),),
        )
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        try:
            session = await service.create_session(workspace_id="project")
            waiting = await service.submit(session.session_id, "write", "first")
            assert waiting.status.value == "waiting_approval"
            actual_decide = service.decide

            async def decide_then_remove(*args, **kwargs):
                result = await actual_decide(*args, **kwargs)
                await service.remove_project("project")
                return result

            with patch.object(service, "decide", side_effect=decide_then_remove):
                await service.decide_and_remember(
                    session.session_id,
                    waiting.run_id.value,
                    "first",
                    "patch-call",
                    True,
                    PermissionLifetime.ALWAYS,
                )
            assert await service.store.list_rules("default", limit=10) == ()
            await service.add_project(project)
            assert await service.store.list_rules("default", limit=10) == ()
        finally:
            await service.close()

    asyncio.run(scenario())


def test_submit_waiting_for_removal_cannot_start_in_revoked_project(tmp_path):
    project = tmp_path / "project"
    project.mkdir()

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
        store = SQLiteControlStore(paths.control_db)
        await store.open()
        await store.replace_workspace_grants("default", (WorkspaceConfig("project", project),))
        await store.close()
        service = await create_local_service(
            LocalServiceConfig(paths, "test/model", schema_version=1),
            ServiceDependencies(model=Model()),
        )
        entered = asyncio.Event()
        release = asyncio.Event()
        original = service.store.replace_workspace_grants

        async def delayed(*args, **kwargs):
            entered.set()
            await release.wait()
            return await original(*args, **kwargs)

        try:
            session = await service.create_session(workspace_id="project")
            with patch.object(service.store, "replace_workspace_grants", side_effect=delayed):
                removing = asyncio.create_task(service.remove_project("project"))
                await entered.wait()
                submitting = asyncio.create_task(
                    service.submit(session.session_id, "work", "first")
                )
                release.set()
                await removing
                with pytest.raises(ValueError):
                    await submitting
            assert await service.current_run(session.session_id) is None
        finally:
            release.set()
            await service.close()

    asyncio.run(scenario())


def test_project_prefix_avoids_existing_mcp_tool_name(tmp_path):
    project = tmp_path / "project"
    project.mkdir()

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
            workspaces=(WorkspaceConfig("server", project),),
        )
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        try:
            registry = service._project_registry
            assert registry is not None
            registry.reserve_names(frozenset({"server__file_read"}))
            assert "server__file_read" not in {spec.name for spec in registry.snapshot.specs}
            assert not registry.is_local_name("server__file_read")
            assert len(registry.snapshot.specs) == 6
        finally:
            await service.close()

    asyncio.run(scenario())
