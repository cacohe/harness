from __future__ import annotations

import asyncio
from urllib.parse import parse_qs, urlsplit

import httpx
import uvicorn
from src.cli.main import app
from typer.testing import CliRunner


def test_desktop_bootstraps_real_service_and_stops_when_window_closes(tmp_path, monkeypatch):
    config = tmp_path / "harness.toml"
    config.write_text('model = "test/model"\nprofile_id = "desktop-test"\n', encoding="utf-8")
    granted = []
    servers = []

    async def serve(server):
        servers.append(server)
        server.started = True
        async with asyncio.timeout(5):
            while not server.should_exit:
                await asyncio.sleep(0.01)

    async def launch(url):
        parsed = urlsplit(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        assert origin == "http://127.0.0.1:8765"
        assert parsed.query == "desktop=1"
        grant = parse_qs(parsed.fragment)["bootstrap"][0]
        granted.append(grant)

        transport = httpx.ASGITransport(app=servers[0].config.app)
        async with httpx.AsyncClient(transport=transport, base_url=origin) as client:
            exchange = await client.post(
                "/v1/browser-sessions/exchange", headers={"Origin": origin}, json={"grant": grant}
            )
            assert exchange.status_code == 200
            headers = {"Origin": origin, "Authorization": f"Bearer {exchange.json()['token']}"}
            created = await client.post("/v1/sessions", headers=headers, json={})
            assert created.status_code == 201
            assert created.json()["profile_id"] == "desktop-test"
            replay = await client.post(
                "/v1/browser-sessions/exchange", headers={"Origin": origin}, json={"grant": grant}
            )
            assert replay.status_code == 401

    monkeypatch.setattr(uvicorn.Server, "serve", serve)
    monkeypatch.setattr("src.cli.main.desktop_launcher", lambda _root: launch)

    result = CliRunner().invoke(app, ["--config", str(config), "desktop"])

    assert result.exit_code == 0, result.exception
    assert len(servers) == 1 and servers[0].should_exit
    assert len(granted) == 1 and granted[0] not in result.output
