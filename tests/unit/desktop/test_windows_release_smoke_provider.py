from __future__ import annotations

import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import httpx

ROOT = Path(__file__).parents[3]


def test_release_smoke_port_is_published_after_content_is_complete(tmp_path, monkeypatch):
    from scripts.windows_release_smoke_provider import _publish_port

    port_file = tmp_path / "provider-port.txt"
    ready_to_publish = Event()
    allow_publish = Event()
    replace = Path.replace

    def pause_before_publish(source, target):
        assert target == port_file
        assert source.read_text(encoding="ascii") == "54321"
        assert not port_file.exists()
        ready_to_publish.set()
        assert allow_publish.wait(timeout=5)
        return replace(source, target)

    monkeypatch.setattr(Path, "replace", pause_before_publish)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(_publish_port, port_file, 54321)
        try:
            assert ready_to_publish.wait(timeout=5)
            assert not port_file.exists()
        finally:
            allow_publish.set()
        future.result(timeout=5)
    assert port_file.read_text(encoding="ascii") == "54321"


def test_release_smoke_provider_validates_two_deepseek_requests(tmp_path):
    port_file = tmp_path / "provider-port.txt"
    environment = {
        **os.environ,
        "HARNESS_RELEASE_SMOKE_KEY": "provider-process-secret",
    }
    process = subprocess.Popen(
        [
            sys.executable,
            str(ROOT / "scripts" / "windows_release_smoke_provider.py"),
            "--port-file",
            str(port_file),
            "--requests",
            "2",
        ],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 5
        while not port_file.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert port_file.is_file()
        port = int(port_file.read_text(encoding="ascii"))
        body = {
            "model": "deepseek-chat",
            "messages": [{"role": "user", "content": "Reply OK."}],
            "stream": False,
            "max_tokens": 32,
        }
        with httpx.Client(trust_env=False) as client:
            for _ in range(2):
                response = client.post(
                    f"http://127.0.0.1:{port}/v1/chat/completions",
                    headers={"Authorization": "Bearer provider-process-secret"},
                    json=body,
                    timeout=5,
                )
                assert response.status_code == 200
                assert response.json()["choices"][0]["message"]["content"] == "OK."
        stdout, stderr = process.communicate(timeout=5)
        assert process.returncode == 0
        assert "provider-process-secret" not in stdout
        assert "provider-process-secret" not in stderr
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def test_release_smoke_provider_rejects_wrong_credential_without_echoing_secrets(tmp_path):
    port_file = tmp_path / "provider-port.txt"
    environment = {
        **os.environ,
        "HARNESS_RELEASE_SMOKE_KEY": "expected-provider-secret",
    }
    process = subprocess.Popen(
        [
            sys.executable,
            str(ROOT / "scripts" / "windows_release_smoke_provider.py"),
            "--port-file",
            str(port_file),
            "--requests",
            "1",
        ],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 5
        while not port_file.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert port_file.is_file()
        port = int(port_file.read_text(encoding="ascii"))
        with httpx.Client(trust_env=False) as client:
            response = client.post(
                f"http://127.0.0.1:{port}/v1/chat/completions",
                headers={"Authorization": "Bearer wrong-provider-secret"},
                json={"model": "deepseek-chat", "messages": []},
                timeout=5,
            )
        assert response.status_code == 400
        stdout, stderr = process.communicate(timeout=5)
        assert process.returncode == 1
        combined = stdout + stderr
        assert "expected-provider-secret" not in combined
        assert "wrong-provider-secret" not in combined
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
