import asyncio

import pytest
from httpx import ASGITransport, AsyncClient
from src.core.context.model import ModelResponse
from src.core.persistence.journal import JournalError
from src.service.auth import LocalAuthenticator, MemoryTokenStore
from src.service.composition import ServiceDependencies, create_local_service
from src.service.config import LocalServiceConfig, ServicePaths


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
            state = await service.start_submission(session.session_id, "test", "submission")
            await asyncio.wait_for(started.wait(), 5)
            assert not state.status.terminal
            with pytest.raises(JournalError):
                await service.set_session_archived(session.session_id, archived=True)
            waiter = asyncio.create_task(
                service.start_submission(session.session_id, "test", "submission")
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
        finally:
            finish.set()
            await service.close()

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
                assert (await client.get("/v1/sessions")).status_code == 401
                client.headers["Authorization"] = f"Bearer {token}"
                response = await client.get(
                    "/v1/sessions", headers={"Origin": "https://remote.test"}
                )
                assert response.status_code == 403
                response = await client.post("/v1/sessions", content=b"x" * 1025)
                assert response.status_code == 413
                response = await client.post("/v1/sessions", json={"title": "work"})
                assert response.status_code == 201
                session = response.json()["session_id"]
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
                assert stream.status_code == 200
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
                artifact_id = finished.json()["final_artifacts"][0]["artifact_id"]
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
