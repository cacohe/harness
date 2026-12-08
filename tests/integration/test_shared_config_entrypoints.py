from __future__ import annotations

import asyncio

import httpx
import pytest
from src.service.auth import MemoryTokenStore
from src.service.config import load_service_config
from src.service.server import local_server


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
