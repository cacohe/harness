import asyncio
import json
import sys
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient
from src.application.runtime import RuntimeBusyError
from src.core.context.model import ModelResponse, ModelToolCall
from src.core.execution.errors import RunErrorCode
from src.core.persistence.journal import JournalError
from src.desktop.sessions import DesktopSessionManager
from src.service.auth import LocalAuthenticator, MemoryTokenStore
from src.service.composition import ServiceDependencies, create_local_service
from src.service.config import LocalServiceConfig, ServicePaths, WorkspaceConfig
from src.service.control_store import SessionRecord
from src.service.sse import event_stream


def _desktop_ui_root(tmp_path):
    root = tmp_path / "desktop-ui"
    (root / ".vite").mkdir(parents=True)
    (root / "assets").mkdir()
    (root / "index.html").write_text(
        '<!doctype html><script type="module" src="/desktop/assets/app-abc123.js"></script>',
        encoding="utf-8",
    )
    (root / "assets" / "app-abc123.js").write_text("export {};", encoding="utf-8")
    (root / ".vite" / "manifest.json").write_text(
        json.dumps({"index.html": {"file": "assets/app-abc123.js"}}),
        encoding="utf-8",
    )
    return root


def test_event_stream_ends_at_desktop_credential_deadline():
    class EmptyStore:
        async def read_events(self, *, run_id, after_id, limit):
            await asyncio.sleep(10)
            return []

    async def scenario():
        async def unsettled():
            return False

        deadline = datetime.now(UTC) + timedelta(milliseconds=50)
        stream = event_stream(
            EmptyStore(),
            "run",
            0,
            poll_seconds=1,
            is_settled=unsettled,
            expires_at=deadline,
        )
        async with asyncio.timeout(1):
            assert [chunk async for chunk in stream] == []

    asyncio.run(scenario())


def test_disconnected_submit_waiter_does_not_cancel_accepted_run(tmp_path):
    async def scenario():
        started = asyncio.Event()
        finish = asyncio.Event()

        class Model:
            async def complete(self, request):
                started.set()
                await finish.wait()
                return ModelResponse("finished after the requester left")

        paths = ServicePaths(
            tmp_path / "run.db",
            tmp_path / "tools.db",
            tmp_path / "control.db",
            tmp_path / "artifacts",
        )
        service = await create_local_service(
            LocalServiceConfig(paths, "test/model"), ServiceDependencies(model=Model())
        )
        try:
            session = await service.create_session()
            prompt = "  审查\n" + "代码" * 50
            title = " ".join(prompt.split())[:63] + "…"
            state = await service.start_submission(session.session_id, prompt, "submission")
            await asyncio.wait_for(started.wait(), 5)
            assert not state.status.terminal
            assert (await service.list_sessions(limit=1))[0].title == title
            with pytest.raises(JournalError):
                await service.set_session_archived(session.session_id, archived=True)
            waiter = asyncio.create_task(
                service.start_submission(session.session_id, prompt, "submission")
            )
            await asyncio.sleep(0)
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)
            finish.set()
            async with asyncio.timeout(5):
                while service.submitting(session.session_id, "submission"):
                    await asyncio.sleep(0.01)
            final = await service.current_run(session.session_id)
            assert final is not None
            assert final.run_id == state.run_id
            assert final.final_text == "finished after the requester left"
            await service.submit(session.session_id, "Next task", "second")
            assert (await service.list_sessions(limit=1))[0].title == title
        finally:
            finish.set()
            await service.close()

    asyncio.run(scenario())


def test_project_runs_isolate_tool_catalog_and_shared_checkout(tmp_path):
    async def scenario():
        first = tmp_path / "first"
        second = tmp_path / "second"
        first.mkdir()
        second.mkdir()
        entered = asyncio.Event()
        release = asyncio.Event()
        catalogs = {}

        class Model:
            async def complete(self, request):
                prompt = next(
                    message.content
                    for message in reversed(request.messages)
                    if message.role.value == "user"
                )
                catalogs[prompt] = {tool.workspace_id for tool in request.tools}
                if prompt == "slow":
                    entered.set()
                    await release.wait()
                return ModelResponse("done")

        config = LocalServiceConfig(
            ServicePaths(
                tmp_path / "runs.db",
                tmp_path / "tools.db",
                tmp_path / "control.db",
                tmp_path / "artifacts",
            ),
            "test/model",
            workspaces=(
                WorkspaceConfig("first", first.resolve()),
                WorkspaceConfig("second", second.resolve()),
            ),
        )
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        try:
            slow = await service.create_session(workspace_id="first")
            conflict = await service.create_session(workspace_id="first")
            other = await service.create_session(workspace_id="second")
            await service.start_submission(slow.session_id, "slow", "sub-one")
            await asyncio.wait_for(entered.wait(), 5)
            with pytest.raises(RuntimeBusyError):
                await service.start_submission(conflict.session_id, "conflict", "sub-two")
            await service.submit(other.session_id, "other", "sub-three")
            assert "first" in catalogs["slow"] and "second" not in catalogs["slow"]
            assert "second" in catalogs["other"] and "first" not in catalogs["other"]
        finally:
            release.set()
            await service.close()

    asyncio.run(scenario())


def test_project_changes_routes_require_bound_authorized_git_project(tmp_path):
    import subprocess

    from src.service.api import create_app

    async def scenario():
        project = tmp_path / "Project Name"
        project.mkdir()
        subprocess.run(["git", "-C", str(project), "init", "-q"], check=True)
        (project / "draft.txt").write_text("private draft")

        class Model:
            async def complete(self, request):
                return ModelResponse("done")

        config = LocalServiceConfig(
            ServicePaths(
                tmp_path / "runs.db",
                tmp_path / "tools.db",
                tmp_path / "control.db",
                tmp_path / "artifacts",
            ),
            "test/model",
            workspaces=(WorkspaceConfig("project", project.resolve()),),
        )
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        token = MemoryTokenStore().load_or_create("default")
        app = create_app(
            service,
            LocalAuthenticator(token, port=8765),
            max_request_bytes=4096,
            max_list_items=128,
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                bound = await service.create_session(workspace_id="project")
                legacy = await service.create_session()
                path = f"/v1/sessions/{bound.session_id}/project-changes"
                assert (await client.get(path)).status_code == 401
                client.headers["Authorization"] = f"Bearer {token}"
                response = await client.get(path)
                assert response.status_code == 200
                assert response.json()["files"][0]["path"] == "draft.txt"
                single = await client.get(f"/v1/sessions/{bound.session_id}")
                assert single.status_code == 200
                assert single.json()["workspace_id"] == "project"
                named = await client.get("/v1/sessions", params={"q": "name"})
                assert [item["session_id"] for item in named.json()["sessions"]] == [
                    bound.session_id
                ]
                assert (await client.get(path + "/diff", params={"path": "draft.txt"})).json()[
                    "diff"
                ] == ""
                assert (
                    await client.get(path + "/diff", params={"path": "../secret"})
                ).status_code == 400
                assert (
                    await client.get(f"/v1/sessions/{legacy.session_id}/project-changes")
                ).status_code == 400
        finally:
            await service.close()

    asyncio.run(scenario())


def test_project_checkout_reservation_survives_pending_approval_and_restart(tmp_path):
    async def scenario():
        workspace = tmp_path / "project"
        workspace.mkdir()

        class Model:
            async def complete(self, request):
                if any(message.content == "first" for message in request.messages):
                    return ModelResponse(
                        tool_calls=(
                            ModelToolCall(
                                "approval-call",
                                "project__apply_patch",
                                json.dumps(
                                    {
                                        "path": "pending.txt",
                                        "sha256_before": "missing",
                                        "patch": "--- /dev/null\n+++ b/pending.txt\n@@ -0,0 +1,1 @@\n+pending\n",
                                    }
                                ),
                            ),
                        )
                    )
                return ModelResponse("done")

        config = LocalServiceConfig(
            ServicePaths(
                tmp_path / "runs.db",
                tmp_path / "tools.db",
                tmp_path / "control.db",
                tmp_path / "artifacts",
            ),
            "test/model",
            workspaces=(WorkspaceConfig("project", workspace.resolve()),),
        )
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        first = await service.create_session(workspace_id="project")
        second = await service.create_session(workspace_id="project")
        state = await service.start_submission(first.session_id, "first", "first-submission")
        async with asyncio.timeout(5):
            while (
                head := await service.current_run(first.session_id)
            ).status.value != "waiting_approval":
                await asyncio.sleep(0.01)
        assert head is not None
        with pytest.raises(RuntimeBusyError):
            await service.start_submission(second.session_id, "second", "second-submission")
        await service.close()

        reopened = await create_local_service(config, ServiceDependencies(model=Model()))
        try:
            with pytest.raises(RuntimeBusyError):
                await reopened.start_submission(second.session_id, "second", "second-submission")
            await reopened.cancel(first.session_id, state.run_id.value)
            finished = await reopened.submit(second.session_id, "second", "second-submission")
            assert finished.status.terminal
        finally:
            await reopened.close()

    asyncio.run(scenario())


def test_service_routes_require_local_auth_and_replay_submission(tmp_path):
    from src.service.api import create_app

    class Model:
        async def complete(self, request):
            return ModelResponse("a" * 70_000)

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
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        token = MemoryTokenStore().load_or_create("default")
        app = create_app(
            service,
            LocalAuthenticator(token, port=8765),
            max_request_bytes=1024,
            max_list_items=128,
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                assert (await client.get("/v1/health")).json() == {"status": "ok"}
                assert (await client.get("/v1/context")).status_code == 401
                assert (await client.get("/v1/sessions")).status_code == 401
                client.headers["Authorization"] = f"Bearer {token}"
                assert (await client.get("/v1/context")).json() == {
                    "model": "test/model",
                    "workspaces": [],
                }
                response = await client.get(
                    "/v1/sessions", headers={"Origin": "https://remote.test"}
                )
                assert response.status_code == 403
                response = await client.post("/v1/sessions", content=b"x" * 1025)
                assert response.status_code == 413
                response = await client.post("/v1/sessions", json={"title": "work"})
                assert response.status_code == 201
                session = response.json()["session_id"]
                assert response.json()["workspace_id"] is None
                renamed = await client.patch(
                    f"/v1/sessions/{session}", json={"title": "Renamed", "pinned": True}
                )
                assert renamed.status_code == 200
                assert renamed.json()["title"] == "Renamed" and renamed.json()["pinned"] is True
                assert [
                    item["session_id"]
                    for item in (await client.get("/v1/sessions", params={"q": "renamed"})).json()[
                        "sessions"
                    ]
                ] == [session]
                assert (
                    await client.post("/v1/sessions", json={"workspace_id": "not-granted"})
                ).status_code == 400
                url = f"/v1/sessions/{session}/messages"
                body = {"message": "hello", "submission_id": "replay"}
                first = await client.post(url, json=body)
                assert first.status_code in (200, 202)
                duplicate = await client.post(url, json=body)
                assert duplicate.status_code in (200, 202)
                run = first.json()["run_id"]
                assert duplicate.json()["run_id"] == run
                response = await client.get(
                    f"/v1/runs/{run}", params={"session_id": session, "submission_id": "replay"}
                )
                assert response.status_code == 200
                assert response.json()["run_id"] == run
                params = {"session_id": session, "submission_id": "replay"}
                stream = await client.get(f"/v1/runs/{run}/events", params=params)
                assert stream.status_code == 200, stream.text
                assert "event: submission.accepted" in stream.text
                ids = [
                    line.removeprefix("id: ")
                    for line in stream.text.splitlines()
                    if line.startswith("id: ")
                ]
                assert ids
                replay = await client.get(
                    f"/v1/runs/{run}/events", params=params, headers={"Last-Event-ID": ids[-1]}
                )
                assert "id:" not in replay.text
                finished = await client.get(f"/v1/runs/{run}", params=params)
                reader = service._reader
                calls = []

                class RecordingReader:
                    async def read_page(self, session_id, before_sequence, limit):
                        calls.append((session_id.value, before_sequence, limit))
                        return await reader.read_page(session_id, before_sequence, limit)

                service._reader = RecordingReader()
                newest_timeline = await client.get(
                    f"/v1/sessions/{session}/timeline", params={"limit": 1}
                )
                assert newest_timeline.status_code == 200
                assert newest_timeline.headers["cache-control"] == "no-store"
                newest_payload = newest_timeline.json()
                assert [item["kind"] for item in newest_payload["interactions"]] == [
                    "assistant_message"
                ]
                assert calls == [(session, None, 1)]
                older_timeline = await client.get(
                    f"/v1/sessions/{session}/timeline",
                    params={
                        "limit": 1,
                        "before": newest_payload["next_before_sequence"],
                    },
                )
                older_payload = older_timeline.json()
                assert [item["kind"] for item in older_payload["interactions"]] == ["user_message"]
                seen_sequences = {
                    item["sequence_from"]
                    for item in newest_payload["interactions"] + older_payload["interactions"]
                }
                assert len(seen_sequences) == 2
                assert (
                    older_payload["interactions"][0]["sequence_from"]
                    < newest_payload["interactions"][0]["sequence_from"]
                )
                for params_value in (
                    {"limit": 0},
                    {"limit": 129},
                    {"before": 0},
                    {"before": 1 << 63},
                    {"before": "invalid"},
                ):
                    assert (
                        await client.get(f"/v1/sessions/{session}/timeline", params=params_value)
                    ).status_code == 400
                archived = await client.post(f"/v1/sessions/{session}/archive")
                assert archived.status_code == 204
                archived_run = await client.get(f"/v1/sessions/{session}/run")
                assert archived_run.status_code == 200
                assert archived_run.json()["run_id"] == run
                archived_timeline = await client.get(
                    f"/v1/sessions/{session}/timeline", params={"limit": 1}
                )
                assert archived_timeline.status_code == 200
                assert [item["kind"] for item in archived_timeline.json()["interactions"]] == [
                    "assistant_message"
                ]
                artifact_id = finished.json()["final_artifacts"][0]["artifact_id"]
                archived_artifact = await client.get(
                    f"/v1/artifacts/{artifact_id}", params={**params, "run_id": run}
                )
                assert archived_artifact.status_code == 200
                assert archived_artifact.json()["size_bytes"] == 70_000
                assert (
                    await client.post(
                        f"/v1/sessions/{session}/messages",
                        json={"message": "must stay archived", "submission_id": "archived"},
                    )
                ).status_code == 404
                assert (await client.post(f"/v1/sessions/{session}/restore")).status_code == 204
                assert (
                    await client.get(f"/v1/sessions/{session}/timeline", params={"limit": 1})
                ).status_code == 200
                await service.store.upsert_session(
                    SessionRecord(
                        "foreign-session",
                        "foreign-profile",
                        None,
                        "2026-12-01T00:00:00Z",
                        "2026-12-01T00:00:00Z",
                    )
                )
                assert (
                    await client.get("/v1/sessions/foreign-session/timeline")
                ).status_code == 404
                empty_session = (await client.post("/v1/sessions", json={})).json()["session_id"]
                recent = await client.get("/v1/tasks", params={"limit": 2})
                assert recent.status_code == 200
                assert recent.json() == {
                    "tasks": [
                        {
                            "session_id": session,
                            "run_id": run,
                            "submission_id": "replay",
                            "status": "completed",
                        }
                    ],
                    "next_cursor": None,
                }
                assert empty_session != session
                first_page = (await client.get("/v1/tasks", params={"limit": 1})).json()
                second_page = (
                    await client.get(
                        "/v1/tasks", params={"limit": 1, "before": first_page["next_cursor"]}
                    )
                ).json()
                assert first_page["tasks"] + second_page["tasks"] == recent.json()["tasks"]
                assert second_page["next_cursor"] is None
                assert (await client.get("/v1/tasks", params={"limit": 129})).status_code == 400
                artifact = await client.get(
                    f"/v1/artifacts/{artifact_id}", params={**params, "run_id": run}
                )
                assert artifact.json()["size_bytes"] == 70_000
                content = await client.get(
                    f"/v1/artifacts/{artifact_id}/content",
                    params={**params, "run_id": run, "offset": 65536, "limit": 10000},
                )
                assert content.content == b"a" * (70_000 - 65_536)
                download = await client.get(
                    f"/v1/artifacts/{artifact_id}/download", params={**params, "run_id": run}
                )
                assert download.content == b"a" * 70_000
                assert download.headers["content-length"] == "70000"
                missing = await client.get(
                    f"/v1/artifacts/{artifact_id}", params={**params, "run_id": "unknown"}
                )
                assert missing.status_code == 404
                archived = await client.post(f"/v1/sessions/{session}/archive")
                assert archived.status_code == 204
                assert (await client.get(f"/v1/runs/{run}", params=params)).status_code == 404
                assert (await client.get("/v1/tasks")).json()["tasks"] == []
                archived_sessions = (await client.get("/v1/sessions?archived=true")).json()
                assert [item["session_id"] for item in archived_sessions["sessions"]] == [session]
                restored = await client.post(f"/v1/sessions/{session}/restore")
                assert restored.status_code == 204
                assert (await client.get(f"/v1/runs/{run}", params=params)).status_code == 200
        finally:
            await service.close()

    asyncio.run(scenario())


def test_desktop_session_exchange_is_not_a_browser_entry(tmp_path):
    from src.service.api import create_app
    from src.service.composition import SystemClock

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
            model="test/model",
        )
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        keyring_token = MemoryTokenStore().load_or_create("default")
        desktop_sessions = DesktopSessionManager("default", SystemClock())
        authenticator = LocalAuthenticator(
            keyring_token,
            port=8765,
            desktop_sessions=desktop_sessions,
        )
        app = create_app(
            service,
            authenticator,
            desktop_sessions=desktop_sessions,
            max_request_bytes=1024,
            max_list_items=128,
            desktop_ui_root=_desktop_ui_root(tmp_path),
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                assert (
                    await client.post(
                        "/v1/browser-sessions",
                        headers={"Authorization": f"Bearer {keyring_token}"},
                    )
                ).status_code == 404
                grant = desktop_sessions.issue_bootstrap()

                for origin in (None, "https://remote.test"):
                    rejected = await client.post(
                        "/v1/desktop-sessions/exchange",
                        json={"grant": grant},
                        headers={} if origin is None else {"Origin": origin},
                    )
                    assert rejected.status_code == 403
                    assert grant not in rejected.text

                exchanged = await client.post(
                    "/v1/desktop-sessions/exchange",
                    json={"grant": grant},
                    headers={"Origin": "http://127.0.0.1:8765"},
                )
                assert exchanged.status_code == 200
                assert exchanged.headers["cache-control"] == "no-store"
                desktop_token = exchanged.json()["token"]
                desktop_headers = {
                    "Authorization": f"Bearer {desktop_token}",
                    "Origin": "http://127.0.0.1:8765",
                }
                assert (
                    await client.get(
                        "/v1/sessions",
                        headers={"Authorization": f"Bearer {desktop_token}"},
                    )
                ).status_code == 200

                replay = await client.post(
                    "/v1/desktop-sessions/exchange",
                    json={"grant": grant},
                    headers={"Origin": "http://127.0.0.1:8765"},
                )
                assert replay.status_code == 401
                assert grant not in replay.text

                for content in (b'{"grant":', b"{}", b'{"grant":42}'):
                    malformed = await client.post(
                        "/v1/desktop-sessions/exchange",
                        content=content,
                        headers={
                            "Content-Type": "application/json",
                            "Origin": "http://127.0.0.1:8765",
                        },
                    )
                    assert malformed.status_code == 401
                    assert grant not in malformed.text

                assert (
                    await client.delete("/v1/browser-sessions/current", headers=desktop_headers)
                ).status_code == 404
                desktop_sessions.revoke_all()
                assert (
                    await client.get("/v1/sessions", headers=desktop_headers)
                ).status_code == 401
        finally:
            await service.close()

    asyncio.run(scenario())


def test_desktop_authenticated_event_stream_ends_when_token_expires(tmp_path):
    from src.service.api import create_app
    from src.service.composition import SystemClock

    started = asyncio.Event()
    finish = asyncio.Event()

    class Model:
        async def complete(self, request):
            started.set()
            await finish.wait()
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
        )
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        keyring_token = MemoryTokenStore().load_or_create("default")
        desktop_sessions = DesktopSessionManager("default", SystemClock(), token_ttl_seconds=1)
        authenticator = LocalAuthenticator(
            keyring_token, port=8765, desktop_sessions=desktop_sessions
        )
        app = create_app(
            service,
            authenticator,
            desktop_sessions=desktop_sessions,
            max_request_bytes=1024,
            max_list_items=128,
            event_poll_seconds=0.01,
            desktop_ui_root=_desktop_ui_root(tmp_path),
        )
        headers = {"Authorization": f"Bearer {keyring_token}"}
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test", headers=headers
            ) as client:
                session = (await client.post("/v1/sessions", json={})).json()["session_id"]
                submitted = await client.post(
                    f"/v1/sessions/{session}/messages",
                    json={"message": "wait", "submission_id": "desktop-expiry"},
                )
                assert submitted.status_code == 202
                await asyncio.wait_for(started.wait(), 1)
                run_id = submitted.json()["run_id"]
                params = {"session_id": session, "submission_id": "desktop-expiry"}
                # Start the short desktop-token lifetime after the run setup is complete.
                origin = "http://127.0.0.1:8765"
                token, _ = desktop_sessions.exchange(
                    desktop_sessions.issue_bootstrap(), origin=origin, port=8765
                )
                client.headers.update({"Authorization": f"Bearer {token}", "Origin": origin})
                before = asyncio.get_running_loop().time()
                async with asyncio.timeout(2):
                    response = await client.get(f"/v1/runs/{run_id}/events", params=params)
                assert response.status_code == 200
                assert asyncio.get_running_loop().time() - before < 1.5
                assert "event: submission.accepted" in response.text
        finally:
            finish.set()
            await service.close()

    asyncio.run(scenario())


def test_desktop_static_routes_are_only_mounted_for_desktop(tmp_path):
    from src.service.api import create_app

    class Model:
        async def complete(self, request):
            return ModelResponse("done")

    desktop_ui_root = _desktop_ui_root(tmp_path)

    async def scenario():
        service = await create_local_service(
            LocalServiceConfig(
                ServicePaths(
                    tmp_path / "runs.db",
                    tmp_path / "tools.db",
                    tmp_path / "control.db",
                    tmp_path / "artifacts",
                ),
                model="test/model",
            ),
            ServiceDependencies(model=Model()),
        )
        token = MemoryTokenStore().load_or_create("default")
        authenticator = LocalAuthenticator(token, port=8765)
        app = create_app(
            service,
            authenticator,
            max_request_bytes=1024,
            max_list_items=128,
        )
        desktop_app = create_app(
            service,
            authenticator,
            max_request_bytes=1024,
            max_list_items=128,
            desktop_ui_root=desktop_ui_root,
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                for route in (
                    "/",
                    "/desktop",
                    "/desktop/assets/app-abc123.js",
                    "/v1/desktop-sessions/exchange",
                ):
                    assert (await client.get(route)).status_code == 404
                assert (
                    await client.post("/v1/desktop-sessions/exchange", json={})
                ).status_code == 404
            async with AsyncClient(
                transport=ASGITransport(app=desktop_app), base_url="http://test"
            ) as client:
                assert (await client.get("/")).status_code == 404
                for route in ("/desktop",):
                    response = await client.get(route)
                    assert response.status_code == 200
                    assert response.headers["cache-control"] == "no-store"
                    assert response.headers["x-content-type-options"] == "nosniff"
                    assert response.headers["referrer-policy"] == "no-referrer"
                    assert response.headers["x-frame-options"] == "DENY"
                    assert "default-src 'none'" in response.headers["content-security-policy"]
                    assert "<script" in response.text

                asset = await client.get("/desktop/assets/app-abc123.js")
                assert asset.status_code == 200
                assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"
                assert asset.headers["x-content-type-options"] == "nosniff"

                auth = {"Authorization": f"Bearer {token}"}
                for route in (
                    "/unknown",
                    "/desktop/assets/missing.js",
                    "/desktop/assets/%2e%2e/index.html",
                    "/v1/unknown",
                    "/v1/artifacts/missing/download?session_id=missing&run_id=missing&submission_id=missing",
                ):
                    response = await client.get(route, headers=auth)
                    assert response.status_code == 404, (route, response.text)
        finally:
            await service.close()

    asyncio.run(scenario())


def test_permission_resources_derive_rules_from_owned_pending_calls(tmp_path):
    from src.service.api import create_app

    workspace = tmp_path / "workspace"
    workspace.mkdir()

    def patch_call(identifier, path):
        patch = f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1,1 @@\n+created\n"
        arguments = json.dumps(
            {"path": path, "sha256_before": "missing", "patch": patch},
            separators=(",", ":"),
        )
        return ModelResponse(
            tool_calls=(ModelToolCall(identifier, "project__apply_patch", arguments),)
        )

    def command_call(identifier):
        arguments = json.dumps(
            {"argv": [sys.executable, "-c", "print('secret-command-argument')"]},
            separators=(",", ":"),
        )
        return ModelResponse(
            tool_calls=(ModelToolCall(identifier, "project__run_command", arguments),)
        )

    class Model:
        calls = 0

        async def complete(self, request):
            self.calls += 1
            if self.calls == 1:
                return patch_call("deny-call", "denied.txt")
            if self.calls == 3:
                return patch_call("allow-call", "allowed.txt")
            if self.calls == 5:
                return command_call("command-call")
            return ModelResponse("done")

    async def start(client, message, submission):
        session = (await client.post("/v1/sessions", json={})).json()["session_id"]
        waiting = await client.post(
            f"/v1/sessions/{session}/messages",
            json={"message": message, "submission_id": submission},
        )
        assert waiting.status_code == 202
        body = waiting.json()
        for _ in range(100):
            if body["status"] == "waiting_approval":
                break
            await asyncio.sleep(0.01)
            body = (
                await client.get(
                    f"/v1/runs/{body['run_id']}",
                    params={"session_id": session, "submission_id": submission},
                )
            ).json()
        assert body["status"] == "waiting_approval"
        return session, body

    async def scenario():
        config = LocalServiceConfig(
            ServicePaths(
                tmp_path / "runs.db",
                tmp_path / "tools.db",
                tmp_path / "control.db",
                tmp_path / "artifacts",
            ),
            model="test/model",
            max_list_items=2,
            workspaces=(WorkspaceConfig("project", workspace.resolve()),),
        )
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        token = MemoryTokenStore().load_or_create("default")
        app = create_app(
            service,
            LocalAuthenticator(token, port=8765),
            max_request_bytes=4096,
            max_list_items=2,
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                assert (await client.get("/v1/permissions")).status_code == 401
                client.headers["Authorization"] = f"Bearer {token}"
                assert (
                    await client.post(
                        "/v1/permissions",
                        json={"path": str(workspace.resolve()), "command": "echo secret"},
                    )
                ).status_code == 400

                denied_session, denied = await start(client, "deny", "deny-submission")
                created = await client.post(
                    "/v1/permissions",
                    json={
                        "session_id": denied_session,
                        "run_id": denied["run_id"],
                        "submission_id": "deny-submission",
                        "tool_call_id": "deny-call",
                        "effect": "deny",
                        "lifetime": "always",
                    },
                )
                assert created.status_code == 201
                denied_rule = created.json()
                assert denied_rule["effect"] == "deny"
                assert denied_rule["target"] == {
                    "tool_name": "project__apply_patch",
                    "operation": "write",
                    "workspace_id": "project",
                    "resource": "denied.txt",
                    "command_family": None,
                }
                denied_result = await client.post(
                    f"/v1/runs/{denied['run_id']}/approvals/deny-call",
                    json={
                        "session_id": denied_session,
                        "submission_id": "deny-submission",
                        "approved": True,
                        "remember": "always",
                    },
                )
                assert denied_result.status_code == 200
                assert denied_result.json()["status"] == "completed"
                assert not (workspace / "denied.txt").exists()

                allowed_session, allowed = await start(client, "allow", "allow-submission")
                approved = await client.post(
                    f"/v1/runs/{allowed['run_id']}/approvals/allow-call",
                    json={
                        "session_id": allowed_session,
                        "submission_id": "allow-submission",
                        "approved": True,
                        "remember": "session",
                    },
                )
                assert approved.status_code == 200
                assert approved.json()["status"] == "completed"
                assert (workspace / "allowed.txt").read_text(encoding="utf-8") == "created\n"

                first = (await client.get("/v1/permissions", params={"limit": 1})).json()
                assert len(first["permissions"]) == 1
                assert first["next_cursor"] is not None
                second = (
                    await client.get(
                        "/v1/permissions",
                        params={"limit": 2, "before": first["next_cursor"]},
                    )
                ).json()
                rules = first["permissions"] + second["permissions"]
                assert len(rules) == 3
                assert {item["effect"] for item in rules} == {"allow", "deny"}
                assert {item["lifetime"] for item in rules} == {"session", "always"}
                rendered = json.dumps(rules)
                assert "sha256_before" not in rendered and "+++" not in rendered

                audit = (await client.get("/v1/audit", params={"limit": 2})).json()
                assert len(audit["audit"]) == 2
                assert audit["next_cursor"] is not None
                assert "+++" not in json.dumps(audit)
                assert (
                    await client.get("/v1/audit", params={"before": "../bad"})
                ).status_code == 400

                allow_rule = next(item for item in rules if item["effect"] == "allow")
                endpoint = f"/v1/permissions/{allow_rule['rule_id']}"
                assert (await client.delete(endpoint)).status_code == 204
                assert (await client.delete(endpoint)).status_code == 204

                command_session, command = await start(client, "command", "command-submission")
                command_rule = await client.post(
                    "/v1/permissions",
                    json={
                        "session_id": command_session,
                        "run_id": command["run_id"],
                        "submission_id": "command-submission",
                        "tool_call_id": "command-call",
                        "effect": "allow",
                        "lifetime": "always",
                    },
                )
                assert command_rule.status_code == 201
                assert command_rule.json()["target"]["command_family"].startswith("python")
                assert "command_digest" not in command_rule.text
                assert "secret-command-argument" not in command_rule.text
                stored = b"".join(path.read_bytes() for path in tmp_path.glob("control.db*"))
                assert b"secret-command-argument" not in stored

                before_conflict = await service.store.list_rules("default", limit=10)
                with patch.object(
                    service,
                    "decide",
                    side_effect=JournalError(RunErrorCode.JOURNAL_CONFLICT),
                ):
                    conflicted = await client.post(
                        f"/v1/runs/{command['run_id']}/approvals/command-call",
                        json={
                            "session_id": command_session,
                            "submission_id": "command-submission",
                            "approved": True,
                            "remember": "always",
                        },
                    )
                assert conflicted.status_code == 409
                assert await service.store.list_rules("default", limit=10) == before_conflict
        finally:
            await service.close()

    asyncio.run(scenario())
