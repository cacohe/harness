import asyncio
from dataclasses import replace

import pytest
from src.service.config import WorkspaceConfig, load_service_config


def base_config(tmp_path):
    source = tmp_path / "harness.toml"
    source.write_text('model = "original"')
    return load_service_config(source)


class Vault:
    def __init__(self):
        self.values = {}

    def set_password(self, service, account, value):
        self.values[service, account] = value

    def get_password(self, service, account):
        return self.values.get((service, account))

    def delete_password(self, service, account):
        del self.values[service, account]


def test_settings_round_trip_uses_vault_and_scopes_to_profile(tmp_path):
    from src.desktop.settings import DesktopSettings, load_settings, save_settings

    config = base_config(tmp_path)
    vault = Vault()
    assert load_settings(config, vault=vault).model == "original"
    settings = DesktopSettings(
        "openai/custom",
        "http://localhost:8000/v1",
        "secret-here",
        (WorkspaceConfig("project", tmp_path),),
    )
    save_settings(config, settings, vault=vault)
    restored = load_settings(config, vault=vault)
    assert restored == settings
    runtime = restored.apply(config)
    assert (runtime.model, runtime.api_base, runtime.api_key, runtime.workspaces) == (
        settings.model,
        settings.api_base,
        settings.api_key,
        settings.workspaces,
    )
    assert settings.api_key not in repr(runtime) + repr(settings)
    assert settings.api_key.encode() not in config.paths.control_db.read_bytes()
    assert load_settings(replace(config, profile_id="second"), vault=vault).model == "original"
    save_settings(config, replace(settings, api_key=None, api_base=None), vault=vault)
    assert not vault.values
    assert load_settings(config, vault=vault).api_key is None


def test_canonical_desktop_settings_write_toml_and_workspace_grants(tmp_path, monkeypatch):
    import sqlite3

    from src.desktop.settings import DesktopSettings, load_settings, save_settings

    source = tmp_path / "config.toml"
    source.write_text(
        'schema_version = 1\n[model]\nname = "openai/old"\ncredential = "env:OPENAI_API_KEY"\n'
    )
    monkeypatch.setenv("OPENAI_API_KEY", "environment-key")
    config = load_service_config(source)
    root = tmp_path / "project"
    root.mkdir()
    original = load_settings(config)
    assert original.model == "openai/old"
    assert original.api_key == "environment-key"
    updated = DesktopSettings(
        "openai/new",
        None,
        original.api_key,
        (WorkspaceConfig("project", root),),
        revision=original.revision,
    )
    save_settings(config, updated)
    assert load_service_config(source).model == "openai/new"
    assert load_settings(load_service_config(source)).workspaces == updated.workspaces
    with sqlite3.connect(config.paths.control_db) as db:
        assert not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='desktop_settings'"
        ).fetchone()


def test_canonical_desktop_menu_can_save_again_after_reopening(tmp_path, monkeypatch):
    from src.cli.main import app
    from src.desktop.launcher import DesktopSettingsRequested
    from typer.testing import CliRunner

    source = tmp_path / "config.toml"
    source.write_text('schema_version = 1\n[model]\nname = "test/original"\n')
    models = []
    changes = iter(["test/first", "test/second"])

    async def run(config, launcher):
        models.append(config.model)
        if len(models) < 3:
            raise DesktopSettingsRequested
        return True

    def edit(settings, config, *, notice=None):
        if notice:
            return None
        return replace(settings, model=next(changes))

    monkeypatch.setattr("src.cli.main.run_desktop", run)
    monkeypatch.setattr("src.cli.main.desktop_launcher", lambda: object())
    monkeypatch.setattr("src.desktop.settings_dialog.edit_settings", edit)
    result = CliRunner().invoke(app, ["--config", str(source), "desktop"])
    assert result.exit_code == 0, result.exception
    assert models == ["test/original", "test/first", "test/second"]


@pytest.mark.parametrize(
    "endpoint, key",
    [
        ("file:///etc", "x"),
        ("https://host/v1?k=x", "x"),
        ("https://guest:pass@host/v1", "x"),
        ("https://host/v1", None),
        ("http://remote/v1", "x"),
    ],
)
def test_invalid_custom_endpoint_rejected_before_save(tmp_path, endpoint, key):
    from src.desktop.settings import DesktopSettings, save_settings

    config = base_config(tmp_path)
    with pytest.raises(ValueError):
        save_settings(config, DesktopSettings("model", endpoint, key, ()), vault=Vault())
    assert not config.paths.control_db.exists()


def test_connection_probe_sends_minimal_request_with_selected_provider(monkeypatch):
    from src.desktop.settings import DesktopSettings, check_connection

    seen = []

    async def provider(**kwargs):
        seen.append(kwargs)
        return {"choices": [{"finish_reason": "stop", "message": {"content": "OK"}}]}

    monkeypatch.setattr("litellm.acompletion", provider)
    settings = DesktopSettings("openai/private", "https://model.example/v1", "private-key", ())
    asyncio.run(check_connection(settings))
    assert len(seen) == 1
    call = seen[0]
    assert (call["model"], call["api_key"], call["api_base"]) == (
        settings.model,
        settings.api_key,
        settings.api_base,
    )
    assert len(call["messages"]) == 1 and "tools" not in call


def test_menu_opens_settings_and_restarts_with_saved_model(tmp_path, monkeypatch):
    from src.cli.main import app
    from src.desktop.launcher import DesktopSettingsRequested
    from src.desktop.settings import load_settings
    from typer.testing import CliRunner

    config = base_config(tmp_path)
    models = []

    async def run(config, launcher):
        models.append(config.model)
        if len(models) == 1:
            raise DesktopSettingsRequested
        return True

    monkeypatch.setattr("src.cli.main.run_desktop", run)
    monkeypatch.setattr("src.cli.main.desktop_launcher", lambda: object())
    monkeypatch.setattr(
        "src.desktop.settings_dialog.edit_settings",
        lambda settings, config, **kw: replace(settings, model="updated"),
    )
    result = CliRunner().invoke(app, ["--config", str(tmp_path / "harness.toml"), "desktop"])
    assert result.exit_code == 0, result.exception
    assert models == ["original", "updated"]
    assert load_settings(config).model == "updated"


def test_missing_saved_workspace_can_be_recovered_at_startup(tmp_path, monkeypatch):
    from src.cli.main import app
    from src.desktop.settings import DesktopSettings, save_settings
    from typer.testing import CliRunner

    config = base_config(tmp_path)
    old = tmp_path / "removed"
    old.mkdir()
    save_settings(config, DesktopSettings("updated", None, None, (WorkspaceConfig("old", old),)))
    old.rmdir()
    models = []

    async def run(config, launcher):
        models.append(config.model)
        return True

    monkeypatch.setattr("src.cli.main.desktop_launcher", lambda: object())
    monkeypatch.setattr("src.cli.main.run_desktop", run)
    monkeypatch.setattr(
        "src.desktop.settings_dialog.edit_settings",
        lambda settings, config, **kw: replace(settings, model="recovered"),
    )
    result = CliRunner().invoke(app, ["--config", str(tmp_path / "harness.toml"), "desktop"])
    assert result.exit_code == 0, result.exception
    assert models == ["recovered"]


def test_repair_preserves_model_and_valid_folders_when_key_and_folder_disappear(tmp_path):
    from src.desktop import settings as desktop

    config = base_config(tmp_path)
    folder, missing = tmp_path / "one", tmp_path / "two"
    folder.mkdir()
    missing.mkdir()
    workspaces = (WorkspaceConfig("one", folder), WorkspaceConfig("two", missing))
    vault = Vault()
    desktop.save_settings(
        config, desktop.DesktopSettings("openai/m", None, "key", workspaces), vault=vault
    )
    missing.rmdir()
    vault.values.clear()
    with pytest.raises(RuntimeError) as caught:
        desktop.load_settings(config, vault=vault)
    candidate = getattr(caught.value, "candidate", None)
    assert candidate == desktop.DesktopSettings(
        "openai/m", None, None, workspaces[:1], credential_unavailable=True
    )


def test_startup_prompts_for_missing_openai_key_and_respects_environment(tmp_path, monkeypatch):
    from src.cli.main import app
    from typer.testing import CliRunner

    source = tmp_path / "harness.toml"
    source.write_text('model = "openai/gpt-4o-mini"')
    calls = []

    async def run(config, launch):
        calls.append("run")
        return True

    def edit(settings, config, *, notice=None):
        calls.append(notice)
        return None

    monkeypatch.setattr("src.cli.main.desktop_launcher", lambda: object())
    monkeypatch.setattr("src.cli.main.run_desktop", run)
    monkeypatch.setattr("src.desktop.settings_dialog.edit_settings", edit)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    args = ["--config", str(source), "desktop"]
    CliRunner().invoke(app, args)
    assert calls and "key" in calls[0].lower()
    calls.clear()
    monkeypatch.setenv("OPENAI_API_KEY", "environment-key")
    assert CliRunner().invoke(app, args).exit_code == 0
    assert calls == ["run"]


def test_custom_endpoint_without_credential_prompts_repair_even_with_cloud_key(
    tmp_path, monkeypatch
):
    from src.desktop.settings import load_settings, missing_key_notice

    source = tmp_path / "config.toml"
    source.write_text(
        'schema_version = 1\n[model]\nname = "openai/gpt-4o-mini"\n'
        'api_base = "http://127.0.0.1:8767/v1"\n'
    )
    monkeypatch.setenv("OPENAI_API_KEY", "cloud-key")

    settings = load_settings(load_service_config(source))
    assert settings.api_key is None
    assert "custom endpoint" in missing_key_notice(settings).lower()


def test_malformed_port_is_redacted_and_unavailable_folder_has_actionable_error(tmp_path):
    from src.desktop.settings import DesktopSettings

    config = base_config(tmp_path)
    settings = DesktopSettings("model", "https://host:secret-port", "key", ())
    with pytest.raises(ValueError) as caught:
        settings.apply(config)
    assert "secret-port" not in str(caught.value)
    folder = tmp_path / "folder"
    folder.mkdir()
    saved = WorkspaceConfig("folder", folder)
    folder.rmdir()
    with pytest.raises(ValueError, match="folder"):
        replace(settings, api_base=None, workspaces=(saved,)).apply(config)


def test_first_run_without_toml_opens_setup_without_authorizing_current_folder(
    tmp_path, monkeypatch
):
    from src.cli.main import app
    from typer.testing import CliRunner

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "config"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "data"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr("src.cli.main.desktop_launcher", lambda: object())
    configured = []

    def edit(settings, config, *, notice):
        from src.desktop.settings_dialog import _form_settings

        assert settings.workspaces == ()
        assert config.paths.control_db == tmp_path / "data" / "harness" / "control.db"
        configured.append(notice)
        return _form_settings(settings, "test/provider", "", "", True, ())

    async def launch(config, _):
        assert config.model == "test/provider"
        return True

    monkeypatch.setattr("src.desktop.settings_dialog.edit_settings", edit)
    monkeypatch.setattr("src.cli.main.run_desktop", launch)
    runner = CliRunner()
    assert runner.invoke(app, ["desktop"]).exit_code == 0
    assert runner.invoke(app, ["desktop"]).exit_code == 0
    assert len(configured) == 1
    assert not (tmp_path / "harness.toml").exists()
    assert (tmp_path / "config" / "harness" / "config.toml").exists()


def test_copied_settings_database_cannot_reuse_or_delete_original_credential(tmp_path):
    import shutil

    from src.desktop import settings as desktop

    first, second = tmp_path / "first", tmp_path / "copy"
    first.mkdir()
    second.mkdir()
    original, copied = base_config(first), base_config(second)
    vault = Vault()
    settings = desktop.DesktopSettings(
        "openai/m", "https://provider.example/v1", "original-key", ()
    )
    desktop.save_settings(original, settings, vault=vault)
    shutil.copy2(original.paths.control_db, copied.paths.control_db)
    with pytest.raises(desktop.SettingsRepairNeeded) as failure:
        desktop.load_settings(copied, vault=vault)
    assert failure.value.candidate.api_key is None
    with pytest.raises(ValueError, match="credential"):
        desktop.save_settings(copied, failure.value.candidate, vault=vault)
    desktop.save_settings(copied, replace(settings, api_key="new-key"), vault=vault)
    assert desktop.load_settings(original, vault=vault) == settings
    assert desktop.load_settings(copied, vault=vault).api_key == "new-key"


def test_endpoint_change_in_database_does_not_release_bound_credential(tmp_path):
    import sqlite3
    from contextlib import closing

    from src.desktop import settings as desktop

    config = base_config(tmp_path)
    vault = Vault()
    settings = desktop.DesktopSettings("openai/m", "https://provider.example/v1", "key", ())
    desktop.save_settings(config, settings, vault=vault)
    with closing(sqlite3.connect(config.paths.control_db)) as db, db:
        db.execute("UPDATE desktop_settings SET api_base = 'https://different.example/v1'")
    with pytest.raises(desktop.SettingsRepairNeeded):
        desktop.load_settings(config, vault=vault)


def test_saved_folder_inside_replaced_symlink_parent_requires_review(tmp_path):
    from src.desktop import settings as desktop

    config = base_config(tmp_path)
    parent = tmp_path / "parent"
    folder = parent / "project"
    folder.mkdir(parents=True)
    desktop.save_settings(
        config, desktop.DesktopSettings("model", None, None, (WorkspaceConfig("one", folder),))
    )
    moved = tmp_path / "moved"
    parent.rename(moved)
    try:
        parent.symlink_to(moved, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink creation unavailable")
    with pytest.raises(desktop.SettingsRepairNeeded) as error:
        desktop.load_settings(config)
    assert error.value.candidate.workspaces == ()


def test_canonical_desktop_repair_for_missing_credential(tmp_path, monkeypatch):
    from src.desktop import settings as desktop
    from src.service.config import load_service_config

    source = tmp_path / "config.toml"
    source.write_text(
        'schema_version = 1\n[model]\nname = "openai/test"\ncredential = "env:MISSING_TEST_KEY"\n'
    )
    monkeypatch.delenv("MISSING_TEST_KEY", raising=False)
    config = load_service_config(source)
    with pytest.raises(desktop.SettingsRepairNeeded) as error:
        desktop.load_settings(config)
    candidate = error.value.candidate
    assert candidate.credential_unavailable
    assert candidate.api_key is None
    repaired = replace(candidate, credential_unavailable=False)
    desktop.save_settings(config, repaired)
    assert load_service_config(source).credential_ref is None


def test_canonical_desktop_keeps_key_when_endpoint_changes(tmp_path, monkeypatch):
    from src.desktop import settings as desktop
    from src.service import model_settings
    from src.service.config import load_service_config

    passwords = {}

    class Store:
        def set_password(self, service, account, key):
            passwords[service, account] = key

        def get_password(self, service, account):
            return passwords.get((service, account))

        def delete_password(self, service, account):
            passwords.pop((service, account), None)

    monkeypatch.setattr(model_settings, "_vault", Store)
    monkeypatch.setenv("TEST_PROVIDER_KEY", "same-key")
    source = tmp_path / "config.toml"
    source.write_text(
        'schema_version = 1\n[model]\nname = "openai/old"\n'
        'api_base = "https://old.example/v1"\n'
        'credential = "env:TEST_PROVIDER_KEY"\n'
    )
    config = load_service_config(source)
    initial = desktop.load_settings(config)
    desktop.save_settings(config, replace(initial, api_base="https://new.example/v1"))
    assert load_service_config(source).credential_ref.startswith("keyring:")
    assert desktop.load_settings(config).api_key == "same-key"
