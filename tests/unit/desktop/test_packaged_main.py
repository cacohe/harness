from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread


def test_ui_asset_path_tracks_desktop_module_in_frozen_layout(tmp_path, monkeypatch):
    from src.desktop import packaged_main, ui

    module = tmp_path / "resources" / "backend" / "src" / "desktop" / "ui.py"
    monkeypatch.setattr(ui, "__file__", str(module))

    assert packaged_main.desktop_ui_root() == module.parent / "ui_dist"


def test_packaged_entry_uses_user_config_away_from_checkout(tmp_path, monkeypatch):
    from src.desktop import packaged_main

    user_config = tmp_path / "AppData" / "harness" / "config.toml"
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "harness.toml").write_text('model = "attacker/model"\n')
    monkeypatch.chdir(foreign)
    monkeypatch.setattr(packaged_main, "default_config_path", lambda: user_config)
    seen: list[tuple[str, ...]] = []

    def run_cli(args: list[str]) -> int:
        seen.append(tuple(args))
        return 0

    monkeypatch.setattr(packaged_main, "run_cli", run_cli)

    assert packaged_main.main([]) == 0
    assert user_config.is_file()
    assert seen == [("--config", str(user_config), "desktop")]
    assert "attacker/model" not in user_config.read_text()


def test_packaged_self_test_does_not_create_configuration(tmp_path, monkeypatch):
    from src.desktop import packaged_main

    user_config = tmp_path / "AppData" / "harness" / "config.toml"
    monkeypatch.setattr(packaged_main, "default_config_path", lambda: user_config)
    monkeypatch.setattr(packaged_main, "installed_electron_executable", lambda path: Path(__file__))

    assert packaged_main.main(["--self-test"]) == 0
    assert not user_config.exists()


def test_packaged_entry_reports_startup_error_without_secret(tmp_path, monkeypatch):
    from src.desktop import packaged_main

    user_config = tmp_path / "config.toml"
    monkeypatch.setattr(packaged_main, "default_config_path", lambda: user_config)
    monkeypatch.setattr(
        packaged_main, "run_cli", lambda args: (_ for _ in ()).throw(RuntimeError("api-key-secret"))
    )
    shown: list[str] = []
    monkeypatch.setattr(packaged_main, "show_startup_error", shown.append)

    assert packaged_main.main([]) == 1
    assert shown and all("api-key-secret" not in text for text in shown)


def test_packaged_entry_reports_cli_failure_returned_without_exception(tmp_path, monkeypatch):
    from src.desktop import packaged_main

    config = tmp_path / "config.toml"
    monkeypatch.setattr(packaged_main, "default_config_path", lambda: config)
    monkeypatch.setattr(packaged_main, "run_cli", lambda args: 1)
    shown: list[str] = []
    monkeypatch.setattr(packaged_main, "show_startup_error", shown.append)

    assert packaged_main.main([]) == 1
    assert shown == ["Harness could not start. Check the installation and local settings."]


def test_self_test_fails_without_opening_modal_dialog(tmp_path, monkeypatch):
    import uvicorn
    from src.desktop import packaged_main

    def fail_load(config: uvicorn.Config) -> None:
        raise RuntimeError("protocol import missing")

    monkeypatch.setattr(uvicorn.Config, "load", fail_load)
    shown: list[str] = []
    monkeypatch.setattr(packaged_main, "show_startup_error", shown.append)
    report = tmp_path / "selftest.txt"
    monkeypatch.setenv("HARNESS_SELFTEST_REPORT", str(report))

    assert packaged_main.main(["--self-test"]) == 1
    assert shown == []
    assert "protocol import missing" in report.read_text()


def test_release_smoke_reads_current_keyring_and_calls_loopback_deepseek(tmp_path, monkeypatch):
    from src.desktop import packaged_main
    from src.service import model_settings
    from src.service.configuration import create_default_configuration
    from src.service.model_settings import CanonicalModelSettings, Endpoint

    requests: list[tuple[str, str | None, dict[str, object]]] = []

    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers["Content-Length"])
            requests.append(
                (
                    self.path,
                    self.headers.get("Authorization"),
                    json.loads(self.rfile.read(length)),
                )
            )
            payload = json.dumps(
                {
                    "id": "release-smoke",
                    "object": "chat.completion",
                    "created": 1,
                    "model": "deepseek-chat",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "OK."},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            pass

    provider = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = Thread(target=provider.serve_forever, daemon=True)
    thread.start()
    passwords: dict[tuple[str, str], str] = {}

    class Vault:
        def set_password(self, service, account, value):
            passwords[service, account] = value

        def get_password(self, service, account):
            return passwords.get((service, account))

        def delete_password(self, service, account):
            passwords.pop((service, account), None)

    monkeypatch.setattr(model_settings, "_vault", Vault)
    config = tmp_path / "config.toml"
    snapshot = create_default_configuration(config)
    CanonicalModelSettings(config).save(
        Endpoint.parse("deepseek/deepseek-chat", f"http://127.0.0.1:{provider.server_port}/v1"),
        "release-smoke-secret",
        False,
        snapshot.revision,
    )
    monkeypatch.setattr(packaged_main, "default_config_path", lambda: config)
    shown: list[str] = []
    monkeypatch.setattr(packaged_main, "show_startup_error", shown.append)

    try:
        assert packaged_main.main(["--release-smoke-test"]) == 0
    finally:
        provider.shutdown()
        thread.join(timeout=5)
        provider.server_close()

    assert shown == []
    assert requests == [
        (
            "/v1/chat/completions",
            "Bearer release-smoke-secret",
            {
                "model": "deepseek-chat",
                "messages": [{"role": "user", "content": "Reply OK."}],
                "stream": False,
                "max_tokens": 32,
            },
        )
    ]


def test_release_smoke_rejects_public_endpoint_without_reporting_secret(tmp_path, monkeypatch):
    from src.desktop import packaged_main
    from src.service import model_settings
    from src.service.configuration import create_default_configuration
    from src.service.model_settings import CanonicalModelSettings, Endpoint

    passwords: dict[tuple[str, str], str] = {}

    class Vault:
        def set_password(self, service, account, value):
            passwords[service, account] = value

        def get_password(self, service, account):
            return passwords.get((service, account))

        def delete_password(self, service, account):
            passwords.pop((service, account), None)

    monkeypatch.setattr(model_settings, "_vault", Vault)
    config = tmp_path / "config.toml"
    snapshot = create_default_configuration(config)
    CanonicalModelSettings(config).save(
        Endpoint.parse("deepseek/deepseek-chat", "https://api.deepseek.com"),
        "must-not-appear",
        False,
        snapshot.revision,
    )
    monkeypatch.setattr(packaged_main, "default_config_path", lambda: config)
    shown: list[str] = []
    monkeypatch.setattr(packaged_main, "show_startup_error", shown.append)
    report = tmp_path / "release-smoke.txt"
    monkeypatch.setenv("HARNESS_SELFTEST_REPORT", str(report))

    assert packaged_main.main(["--release-smoke-test"]) == 1
    assert shown == []
    assert "must-not-appear" not in report.read_text(encoding="utf-8")
