from __future__ import annotations

from pathlib import Path


def test_packaged_entry_uses_user_config_away_from_checkout(tmp_path, monkeypatch):
    from src.desktop import packaged_main

    user_config = tmp_path / "AppData" / "harness" / "config.toml"
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "harness.toml").write_text('model = "attacker/model"\n')
    monkeypatch.chdir(foreign)
    monkeypatch.setattr(packaged_main, "default_config_path", lambda: user_config)
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(packaged_main, "run_cli", lambda args: seen.append(tuple(args)))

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
