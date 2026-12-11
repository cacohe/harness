import asyncio
import json
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import Mock

import httpx
import pytest
from src.core.execution.errors import RunErrorCode
from src.service import model_settings
from src.service.api import create_app
from src.service.auth import LocalAuthenticator, MemoryTokenStore
from src.service.composition import create_local_service
from src.service.config import LocalServiceConfig, ServicePaths
from src.service.model_settings import DesktopModelSettings, Endpoint


@pytest.fixture
def vault(monkeypatch):
    passwords = {}
    backend = Mock()
    backend.set_password.side_effect = lambda service, user, value: passwords.update(
        {service: value}
    )
    backend.get_password.side_effect = lambda service, user: passwords.get(service)
    backend.delete_password.side_effect = lambda service, user: passwords.pop(service)
    monkeypatch.setattr(model_settings, "_vault", lambda: backend)
    return passwords


def test_credentials_scoped_and_environment_fallback(tmp_path, monkeypatch, vault):
    settings = DesktopModelSettings(tmp_path / "prefs.json", "openai/project")
    monkeypatch.setenv("OPENAI_API_KEY", "env-key")
    assert settings.view()["credential"] == "Environment"
    local = Endpoint.parse("openai/local", "http://LOCALHOST:80/v1/")
    assert local.api_base == "http://localhost/v1"
    assert settings.resolve(local).key is None
    settings.save(local, "vault-key", False)
    assert settings.resolve(local).key == "vault-key"
    assert "vault-key" not in settings.path.read_text()
    assert settings.resolve(Endpoint("openai/other", "http://localhost/v2")).key is None
    assert (
        DesktopModelSettings(tmp_path / "other.json", "openai/project").resolve(local).key is None
    )
    settings.save(local, "", True)
    assert not vault and settings.resolve(local).key is None


def test_canonical_custom_endpoint_probe_requires_explicit_credential(tmp_path, monkeypatch):
    from src.service.config import load_service_config
    from src.service.model_settings import CanonicalModelSettings

    source = tmp_path / "config.toml"
    source.write_text('schema_version = 1\n[model]\nname = "openai/gpt-4o-mini"\n')
    monkeypatch.setenv("OPENAI_API_KEY", "cloud-key")

    async def scenario():
        config = load_service_config(source)
        settings = CanonicalModelSettings(source, binding_db=config.paths.control_db)
        service = await create_local_service(config, model_settings=settings)
        token = MemoryTokenStore().load_or_create(config.profile_id)
        app = create_app(
            service,
            LocalAuthenticator(token, port=config.port),
            max_request_bytes=config.max_request_bytes,
            max_list_items=config.max_list_items,
            model_settings=settings,
        )
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(
                    "/v1/model-settings/test",
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "model": "openai/gpt-4o-mini",
                        "api_base": "http://127.0.0.1:1/v1",
                        "api_key": "",
                        "revision": settings.view()["revision"],
                    },
                )
                assert response.status_code == 400
                assert "custom endpoint" in response.json()["error"]["message"].lower()
        finally:
            await service.close()

    asyncio.run(scenario())


def test_deepseek_endpoint_uses_its_environment_key(tmp_path, monkeypatch, vault):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-env-key")
    settings = DesktopModelSettings(tmp_path / "prefs.json", "deepseek/deepseek-chat")

    explicit = Endpoint.parse("deepseek/deepseek-chat", "https://api.deepseek.com/")
    default = Endpoint.parse("deepseek/deepseek-chat", "")

    assert explicit == Endpoint("deepseek/deepseek-chat", "https://api.deepseek.com")
    assert settings.resolve(default).key == "deepseek-env-key"
    assert settings.resolve(default).source == "Environment"


def test_project_model_credentials_apply_until_desktop_settings_are_saved(tmp_path, vault):
    settings = DesktopModelSettings(
        tmp_path / "prefs.json",
        "openai/project",
        project_key="project-key",
        project_base="http://localhost:8000/v1",
    )
    initial, source = settings.active_preferences()
    assert source == "Project configuration"
    assert initial.endpoint == Endpoint("openai/project", "http://localhost:8000/v1")
    assert initial.key == "project-key"

    desktop = Endpoint.parse("openai/desktop", "http://localhost:8001/v1")
    settings.save(desktop, "desktop-key", False)
    active, source = settings.active_preferences()
    assert source == "Desktop settings"
    assert active.endpoint == desktop
    assert active.key == "desktop-key"


def test_failed_preference_write_restores_previous_key(tmp_path, monkeypatch, vault):
    settings = DesktopModelSettings(tmp_path / "prefs.json", "openai/project")
    local = Endpoint.parse("openai/old", "http://localhost:8000/v1")
    settings.save(local, "old-key", False)

    def fail_replace(_self, _target):
        raise OSError("write failed")

    monkeypatch.setattr(type(tmp_path), "replace", fail_replace)
    with pytest.raises(OSError):
        settings.save(Endpoint("openai/new", local.api_base), "new-key", False)
    assert settings.current()[0] == local
    assert settings.resolve(local).key == "old-key"


def test_pinned_settings_survive_edit(tmp_path, vault):
    settings = DesktopModelSettings(tmp_path / "prefs.json", "openai/project")
    local = Endpoint.parse("openai/old", "http://localhost:8000/v1")
    settings.save(local, "old-key", False)

    async def scenario():
        async with settings.operation():
            settings.save(Endpoint("openai/new", local.api_base), "new-key", False)
            assert (await settings.active_model()).key == "old-key"
            assert (await settings.active_model()).endpoint.model == "openai/old"
        async with settings.operation():
            assert (await settings.active_model()).key == "new-key"

    asyncio.run(scenario())


def test_desktop_configuration_probe_chat_and_restart(tmp_path, monkeypatch, vault):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    calls = []

    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, self.headers["Authorization"], payload["model"]))
            if self.headers["Authorization"] == "Bearer reject-me":
                self.send_response(401)
                data = {"error": {"message": "private provider diagnostic reject-me"}}
            else:
                self.send_response(200)
                data = {
                    "id": "response",
                    "object": "chat.completion",
                    "model": payload["model"],
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {"role": "assistant", "content": "Confirmed."},
                        }
                    ],
                }
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

        def log_message(self, *_args):
            pass

    config = LocalServiceConfig(
        ServicePaths(
            tmp_path / "run", tmp_path / "tools", tmp_path / "control", tmp_path / "artifacts"
        ),
        "deepseek/deepseek-chat",
    )

    async def start(base, restart=False):
        settings = DesktopModelSettings(tmp_path / "prefs.json", config.model)
        service = await create_local_service(config, model_settings=settings)
        token = MemoryTokenStore().load_or_create("default")
        app = create_app(
            service,
            LocalAuthenticator(token, port=8765),
            max_request_bytes=8192,
            max_list_items=32,
            model_settings=settings,
        )
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                path = "/v1/model-settings"
                assert (await client.get(path)).status_code == 401
                client.headers["Authorization"] = f"Bearer {token}"
                session = await service.create_session()
                if not restart:
                    assert (await client.get(path)).json()["needs_key"]
                    state = await service.submit(session.session_id, "Hello", "missing")
                    assert state.failure.code == RunErrorCode.MODEL_CONFIG_MISSING
                    body = {
                        "model": "deepseek/deepseek-chat",
                        "api_base": base,
                        "api_key": "reject-me",
                    }
                    with socket.socket() as offline:
                        offline.bind(("127.0.0.1", 0))
                        unavailable = await client.post(
                            path + "/test",
                            json={
                                **body,
                                "api_base": f"http://127.0.0.1:{offline.getsockname()[1]}/v1",
                            },
                        )
                        assert unavailable.json()["error"]["code"] == "model_unreachable"
                        assert "reject-me" not in unavailable.text
                    rejected = await client.post(path + "/test", json=body)
                    assert rejected.json()["error"]["code"] == "model_auth_failed"
                    assert "reject-me" not in rejected.text
                    assert (await client.get(path)).json()["model"] == "deepseek/deepseek-chat"
                    assert not settings.path.exists() and not vault
                    monkeypatch.setenv("DEEPSEEK_API_KEY", "cloud-only")
                    no_key = {**body, "api_key": ""}
                    assert (await client.post(path + "/test", json=no_key)).status_code == 204
                    assert calls[-1][1] == "Bearer local-no-key"
                    body["api_key"] = "endpoint-key"
                    assert (await client.post(path + "/test", json=body)).status_code == 204
                    assert (await client.put(path, json=body)).status_code == 204
                view = await client.get(path)
                assert view.json()["credential"] == "System credential store"
                assert "endpoint-key" not in view.text
                state = await service.submit(session.session_id, "Hello", "chat")
                assert state.final_text == "Confirmed."
                assert calls[-1] == (
                    "/v1/chat/completions",
                    "Bearer endpoint-key",
                    "deepseek-chat",
                )
        finally:
            await service.close()

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}/v1"
        try:
            asyncio.run(start(base))
            asyncio.run(start(base, restart=True))
        finally:
            server.shutdown()
            thread.join()


def test_approval_resume_keeps_original_model_then_next_run_uses_new_model(
    tmp_path, monkeypatch, vault
):
    from src.core.context.model import ModelResponse, ModelToolCall
    from src.service.config import WorkspaceConfig
    from src.service.model_settings import DesktopModelGateway

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    settings = DesktopModelSettings(tmp_path / "prefs.json", "openai/first")
    first = Endpoint.parse("openai/first", "http://localhost:8000/v1")
    second = Endpoint.parse("openai/second", "http://localhost:8001/v1")
    settings.save(first, "first-key", False)
    calls = []

    async def complete(self, request):
        resolved = await self.settings.active_model()
        calls.append((resolved.endpoint, resolved.key))
        if len(calls) == 1:
            return ModelResponse(
                tool_calls=(
                    ModelToolCall(
                        "patch-call",
                        "project__apply_patch",
                        json.dumps(
                            {
                                "path": "created.txt",
                                "sha256_before": "missing",
                                "patch": "--- /dev/null\n+++ b/created.txt\n@@ -0,0 +1,1 @@\n+ok\n",
                            }
                        ),
                    ),
                )
            )
        return ModelResponse("done")

    monkeypatch.setattr(DesktopModelGateway, "complete", complete)
    config = LocalServiceConfig(
        ServicePaths(
            tmp_path / "run", tmp_path / "tools", tmp_path / "control", tmp_path / "artifacts"
        ),
        "openai/first",
        workspaces=(WorkspaceConfig("project", workspace.resolve()),),
    )

    async def scenario():
        service = await create_local_service(config, model_settings=settings)
        try:
            session = await service.create_session()
            waiting = await service.submit(session.session_id, "Create file", "one")
            assert waiting.status.value == "waiting_approval"
            settings.save(second, "second-key", False)
            resumed = await service.decide(
                session.session_id, waiting.run_id.value, "patch-call", True
            )
            assert resumed.final_text == "done"
            next_run = await service.submit(session.session_id, "Continue", "two")
            assert next_run.final_text == "done"
            assert calls == [(first, "first-key"), (first, "first-key"), (second, "second-key")]
            assert not settings._runs
        finally:
            await service.close()

    asyncio.run(scenario())
