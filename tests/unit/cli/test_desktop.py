from __future__ import annotations

import asyncio
import re
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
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

    async def launch(url, native_secret):
        parsed = urlsplit(url)
        assert re.fullmatch(r"[A-Za-z0-9_-]{43}", native_secret)
        assert native_secret not in url
        origin = f"{parsed.scheme}://{parsed.netloc}"
        assert origin == "http://127.0.0.1:8765"
        assert parsed.path == "/desktop"
        assert parsed.query == ""
        grant = parse_qs(parsed.fragment)["bootstrap"][0]
        granted.append(grant)

        transport = httpx.ASGITransport(app=servers[0].config.app)
        async with httpx.AsyncClient(transport=transport, base_url=origin) as client:
            exchange = await client.post(
                "/v1/desktop-sessions/exchange", headers={"Origin": origin}, json={"grant": grant}
            )
            assert exchange.status_code == 200
            headers = {"Origin": origin, "Authorization": f"Bearer {exchange.json()['token']}"}
            created = await client.post("/v1/sessions", headers=headers, json={})
            assert created.status_code == 201
            assert created.json()["profile_id"] == "desktop-test"
            replay = await client.post(
                "/v1/desktop-sessions/exchange", headers={"Origin": origin}, json={"grant": grant}
            )
            assert replay.status_code == 401

    monkeypatch.setattr(uvicorn.Server, "serve", serve)
    monkeypatch.setattr("src.cli.main.desktop_launcher", lambda: launch)

    result = CliRunner().invoke(app, ["--config", str(config), "desktop"])

    assert result.exit_code == 0, result.exception
    assert len(servers) == 1 and servers[0].should_exit
    assert len(granted) == 1 and granted[0] not in result.output


def test_frozen_windowed_service_can_start_without_standard_streams(tmp_path, monkeypatch):
    import sys

    from src.service.auth import MemoryTokenStore
    from src.service.config import load_service_config
    from src.service.server import local_server

    config_path = tmp_path / "harness.toml"
    config_path.write_text('model = "test/model"\n')
    config = load_service_config(config_path)

    async def exercise():
        async with local_server(config, MemoryTokenStore(), desktop=True) as (server, _):
            assert server.config.app is not None

    with monkeypatch.context() as context:
        context.setattr(sys, "frozen", True, raising=False)
        context.setattr(sys, "stdout", None)
        context.setattr(sys, "stderr", None)
        asyncio.run(exercise())


def _process_launcher(tmp_path, source):
    import sys
    import venv

    from src.desktop.launcher import desktop_launcher

    package = tmp_path / "desktop"
    electron = package / "node_modules" / "electron"
    distribution = electron / "dist"
    distribution.mkdir(parents=True)
    venv.EnvBuilder(with_pip=False, symlinks=False).create(distribution)
    binary = distribution / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    (electron / "path.txt").write_text(str(binary.relative_to(distribution)))
    (package / "__main__.py").write_text(source)
    return desktop_launcher(tmp_path)


def test_real_child_receives_grant_on_stdin_without_provider_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret")
    launch = _process_launcher(
        tmp_path,
        "import os, sys\n"
        "assert sys.stdin.read() == 'local-grant\\nprivate-native-secret'\n"
        "assert 'OPENAI_API_KEY' not in os.environ\n",
    )
    asyncio.run(launch("local-grant", "private-native-secret"))


def test_frozen_launcher_starts_installed_shell_without_source_argument(tmp_path, monkeypatch):
    import sys

    from src.desktop.launcher import desktop_launcher

    install = tmp_path / "Harness"
    backend = install / "resources" / "backend"
    backend.mkdir(parents=True)
    (backend / "HarnessBackend.exe").touch()
    if sys.platform == "win32":
        pytest.skip("Windows executable fixture is checked in the installer workflow")
    shell = install / "Harness.exe"
    shell.write_text(
        '#!/bin/sh\ntest "$#" -eq 0 || exit 9\nread grant\ntest "$grant" = local-grant\n'
    )
    shell.chmod(0o700)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(backend / "HarnessBackend.exe"))
    asyncio.run(desktop_launcher()("local-grant"))


def test_frozen_launcher_rejects_missing_installed_shell(tmp_path, monkeypatch):
    import sys

    from src.desktop.launcher import desktop_launcher

    backend = tmp_path / "Harness" / "resources" / "backend"
    backend.mkdir(parents=True)
    (backend / "HarnessBackend.exe").touch()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(backend / "HarnessBackend.exe"))
    with pytest.raises(RuntimeError, match="desktop shell"):
        desktop_launcher()


def test_real_child_nonzero_exit_is_reported(tmp_path):
    launch = _process_launcher(tmp_path, "raise SystemExit(7)\n")
    with pytest.raises(RuntimeError, match="exited unsuccessfully"):
        asyncio.run(launch("local-grant"))


def test_real_child_is_reaped_after_cancellation(tmp_path, monkeypatch):
    launch = _process_launcher(
        tmp_path,
        "import pathlib, sys, time\n"
        "sys.stdin.read()\n"
        "pathlib.Path(__file__).with_name('ready').touch()\n"
        "time.sleep(60)\n",
    )
    processes = []
    spawn = asyncio.create_subprocess_exec

    async def record_spawn(*args, **kwargs):
        process = await spawn(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", record_spawn)

    async def exercise():
        task = asyncio.create_task(launch("local-grant"))
        try:
            async with asyncio.timeout(10):
                while not (tmp_path / "desktop" / "ready").exists():
                    await asyncio.sleep(0.01)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert len(processes) == 1
        assert processes[0].returncode is not None

    asyncio.run(exercise())


def test_process_spawn_failure_propagates(tmp_path, monkeypatch):
    launch = _process_launcher(tmp_path, "")

    async def fail_spawn(*args, **kwargs):
        raise OSError("spawn failed")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fail_spawn)
    with pytest.raises(OSError, match="spawn failed"):
        asyncio.run(launch("local-grant"))


def test_desktop_service_listens_and_releases_port_after_launch_failure(tmp_path):
    import socket

    from src.desktop.launcher import run_desktop
    from src.service.config import load_service_config

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    config_path = tmp_path / "harness.toml"
    config_path.write_text(f'model = "test/model"\nport = {port}\n')
    config = load_service_config(config_path)

    async def launch(url, native_secret):
        async with httpx.AsyncClient(trust_env=False) as client:
            response = await client.get(f"http://127.0.0.1:{port}/v1/health")
            assert response.json() == {"status": "ok"}
        raise RuntimeError("window failed")

    async def exercise():
        with pytest.raises(RuntimeError, match="window failed"):
            await asyncio.wait_for(
                run_desktop(config, launch),
                timeout=15,
            )
        with socket.socket() as probe:
            assert probe.connect_ex(("127.0.0.1", port)) != 0

    asyncio.run(exercise())


def test_reconnects_same_service_with_a_new_grant_and_retires_prior_session(tmp_path):
    import socket

    from src.desktop.launcher import run_desktop
    from src.service.config import load_service_config

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    config_path = tmp_path / "harness.toml"
    config_path.write_text(f'model = "test/model"\nport = {port}\n')
    config = load_service_config(config_path)
    reconnect = _process_launcher(tmp_path, "import sys\nsys.stdin.read()\nraise SystemExit(43)\n")
    sessions = []

    async def launch(url, native_secret):
        origin = f"http://127.0.0.1:{port}"
        async with httpx.AsyncClient(base_url=origin, trust_env=False) as client:
            if sessions:
                denied = await client.get("/v1/sessions", headers=sessions[0])
                assert denied.status_code == 401
            grant = parse_qs(urlsplit(url).fragment)["bootstrap"][0]
            exchanged = await client.post(
                "/v1/desktop-sessions/exchange", headers={"Origin": origin}, json={"grant": grant}
            )
            exchanged.raise_for_status()
            sessions.append(
                {"Origin": origin, "Authorization": "Bearer " + exchanged.json()["token"]}
            )
            if len(sessions) == 1:
                await reconnect(url, native_secret)

    assert asyncio.run(run_desktop(config, launch))
    assert len(sessions) == 2
    assert sessions[0] != sessions[1]


def test_settings_exit_is_reported_to_desktop_entry_point(tmp_path):
    from src.desktop.launcher import DesktopSettingsRequested

    launch = _process_launcher(tmp_path, "import sys\nsys.stdin.read()\nraise SystemExit(42)\n")
    with pytest.raises(DesktopSettingsRequested):
        asyncio.run(launch("local-grant"))


def test_double_click_launcher_uses_the_checkout_environment_from_another_directory(tmp_path):
    import os
    import shutil
    import subprocess
    from pathlib import Path

    if os.name == "nt":
        pytest.skip("POSIX launcher")
    root = tmp_path / "Harness checkout"
    desktop = root / "desktop"
    desktop.mkdir(parents=True)
    launcher = desktop / "Harness.command"
    source = Path(__file__).resolve().parents[3] / "desktop" / launcher.name
    shutil.copy2(source, launcher)
    cli = root / ".venv" / "bin" / "harness"
    cli.parent.mkdir(parents=True)
    cli.write_text('#!/bin/sh\nprintf "%s\\n" "$PWD" "$@"\n')
    cli.chmod(0o700)

    result = subprocess.run([launcher], cwd=tmp_path, check=True, capture_output=True, text=True)
    assert result.stdout.splitlines() == [str(root), "desktop"]
