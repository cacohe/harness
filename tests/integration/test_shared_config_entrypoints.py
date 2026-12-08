from __future__ import annotations

import asyncio
import json
import sys

import httpx
import pytest
from src.service.auth import MemoryTokenStore
from src.service.config import WorkspaceConfig, load_service_config
from src.service.control_store import SQLiteControlStore
from src.service.server import local_server


@pytest.mark.parametrize("desktop", [False, True])
def test_configured_capabilities_reach_both_service_entrypoints(tmp_path, monkeypatch, desktop):
    from src.core.context.model import ModelResponse
    from src.service import composition
    from src.service.composition import ServiceDependencies

    skills = tmp_path / "skills" / "review"
    skills.mkdir(parents=True)
    (skills / "SKILL.md").write_text(
        "---\nname: review\nversion: 1\ndescription: Review code\n---\nCheck code.\n"
    )
    workspace = tmp_path / "project"
    workspace.mkdir()
    digest = "a" * 64
    source = tmp_path / "config.toml"
    source.write_text(
        'schema_version = 1\n[model]\nname = "openai/shared"\n'
        '[agent]\nskills_root = "skills"\n[[agent.mcp_servers]]\n'
        'name = "remote"\ntransport = "http"\nurl = "https://example.com/mcp"\n'
        '[agent.docker]\nworkspace_id = "project"\n'
        f"executable = {json.dumps(sys.executable)}\n"
        f'image = "example.com/tool@sha256:{digest}"\n'
    )

    class Client:
        closed = False

        async def list_tools(self):
            return [{"name": "echo", "inputSchema": {"type": "object"}}]

        async def aclose(self):
            self.closed = True

    class Model:
        async def complete(self, request):
            assert {"load_skill", "remote__echo", "docker_run"} <= {
                tool.name for tool in request.tools
            }
            return ModelResponse("done")

    original = composition.create_local_service
    created = []
    client = Client()

    async def create(config, *, model_settings=None):
        service = await original(
            config,
            ServiceDependencies(model=Model(), mcp_client_factory=lambda _source: client),
            model_settings=model_settings,
        )
        created.append(service)
        return service

    monkeypatch.setattr(composition, "create_local_service", create)

    async def scenario():
        config = load_service_config(source)
        store = SQLiteControlStore(config.paths.control_db)
        await store.open()
        await store.replace_workspace_grants(
            "default", (WorkspaceConfig("project", workspace.resolve()),)
        )
        await store.close()
        async with local_server(config, MemoryTokenStore(), desktop=desktop):
            session = await created[0].create_session()
            result = await created[0].submit(session.session_id, "hello", "submission")
            assert result.final_text == "done"
        assert client.closed

    asyncio.run(scenario())


@pytest.mark.parametrize("desktop", [False, True])
def test_standalone_and_desktop_serve_the_same_model_settings(tmp_path, desktop):
    source = tmp_path / "config.toml"
    source.write_text('schema_version = 1\n[model]\nname = "openai/shared"\n')
    config = load_service_config(source)

    async def scenario():
        tokens = MemoryTokenStore()
        async with local_server(config, tokens, desktop=desktop) as (server, _):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=server.config.app), base_url="http://test"
            ) as client:
                client.headers["Authorization"] = "Bearer " + tokens.load_or_create("default")
                response = await client.get("/v1/model-settings")
                assert response.status_code == 200
                assert response.json()["model"] == "openai/shared"
                assert response.json()["source"] == "Configuration file"
                revision = response.json()["revision"]
                changed = await client.put(
                    "/v1/model-settings",
                    json={"model": "openai/new", "api_base": "", "revision": revision},
                )
                assert changed.status_code == 204
                assert load_service_config(source).model == "openai/new"
                stale = await client.put(
                    "/v1/model-settings",
                    json={"model": "openai/later", "api_base": "", "revision": revision},
                )
                assert stale.status_code == 400

    asyncio.run(scenario())
