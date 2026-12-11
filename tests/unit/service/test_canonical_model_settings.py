from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest
from src.service.config import load_service_config
from src.service.model_settings import Endpoint


def test_replacing_key_defers_old_credential_until_bound_run_finishes(tmp_path, monkeypatch):
    from src.service import model_settings
    from src.service.control_store import SQLiteControlStore
    from src.service.model_settings import CanonicalModelSettings

    passwords: dict[tuple[str, str], str] = {}

    class Vault:
        def set_password(self, service, account, value):
            passwords[service, account] = value

        def get_password(self, service, account):
            return passwords.get((service, account))

        def delete_password(self, service, account):
            passwords.pop((service, account))

    monkeypatch.setattr(model_settings, "_vault", Vault)
    source = tmp_path / "config.toml"
    source.write_text('schema_version = 1\n[model]\nname = "openai/old"\n')
    database = tmp_path / "control.db"

    async def scenario():
        control = SQLiteControlStore(database)
        await control.open()
        await control.close()
        settings = CanonicalModelSettings(source, binding_db=database)
        endpoint = Endpoint.parse("openai/old", "")
        settings.save(endpoint, "old-secret", False, settings.view()["revision"])
        old_reference = load_service_config(source).credential_ref
        assert old_reference is not None
        async with settings.operation():
            settings.pin("running-task")
        settings.save(endpoint, "new-secret", False, settings.view()["revision"])
        assert old_reference in _pending_credentials(database)
        assert "old-secret" in passwords.values()
        reopened = CanonicalModelSettings(source, binding_db=database)
        async with reopened.operation("running-task"):
            assert (await reopened.active_model()).key == "old-secret"
        reopened.release("running-task")
        assert "old-secret" not in passwords.values()
        assert "new-secret" in passwords.values()
        assert _pending_credentials(database) == ()

    asyncio.run(scenario())


def test_remove_key_deletes_unreferenced_owned_credential(tmp_path, monkeypatch):
    from src.service import model_settings
    from src.service.control_store import SQLiteControlStore
    from src.service.model_settings import CanonicalModelSettings

    passwords = {}

    class Vault:
        def set_password(self, service, account, value):
            passwords[service, account] = value

        def get_password(self, service, account):
            return passwords.get((service, account))

        def delete_password(self, service, account):
            passwords.pop((service, account))

    monkeypatch.setattr(model_settings, "_vault", Vault)
    source = tmp_path / "config.toml"
    source.write_text('schema_version = 1\n[model]\nname = "openai/old"\n')
    database = tmp_path / "control.db"

    async def scenario():
        control = SQLiteControlStore(database)
        await control.open()
        await control.close()

    asyncio.run(scenario())
    settings = CanonicalModelSettings(source, binding_db=database)
    endpoint = Endpoint.parse("openai/old", "")
    settings.save(endpoint, "private", False, settings.view()["revision"])
    settings.save(endpoint, "", True, settings.view()["revision"])
    assert load_service_config(source).credential_ref is None
    assert passwords == {}
    assert _pending_credentials(database) == ()


def test_pending_credential_cleanup_retries_after_vault_unlock(tmp_path, monkeypatch):
    from src.service import model_settings
    from src.service.control_store import SQLiteControlStore
    from src.service.model_settings import CanonicalModelSettings

    passwords = {}
    locked = [False]

    class Vault:
        def set_password(self, service, account, value):
            passwords[service, account] = value

        def get_password(self, service, account):
            if locked[0]:
                raise RuntimeError("vault locked")
            return passwords.get((service, account))

        def delete_password(self, service, account):
            passwords.pop((service, account))

    monkeypatch.setattr(model_settings, "_vault", Vault)
    source = tmp_path / "config.toml"
    source.write_text('schema_version = 1\n[model]\nname = "openai/old"\n')
    database = tmp_path / "control.db"

    async def initialize():
        control = SQLiteControlStore(database)
        await control.open()
        await control.close()

    asyncio.run(initialize())
    settings = CanonicalModelSettings(source, binding_db=database)
    endpoint = Endpoint.parse("openai/old", "")
    settings.save(endpoint, "old-secret", False, settings.view()["revision"])
    old_reference = load_service_config(source).credential_ref
    revision = settings.view()["revision"]
    locked[0] = True
    settings.save(endpoint, "new-secret", False, revision)
    assert _pending_credentials(database) == (old_reference,)
    assert "old-secret" in passwords.values()
    locked[0] = False
    CanonicalModelSettings(source, binding_db=database).cleanup_retired_credentials()
    assert _pending_credentials(database) == ()
    assert "old-secret" not in passwords.values()
    assert "new-secret" in passwords.values()


def test_external_settings_defer_cleanup_while_service_is_running(tmp_path, monkeypatch):
    from src.service import model_settings
    from src.service.control_store import SQLiteControlStore
    from src.service.instance_lock import SingleInstanceLock
    from src.service.model_settings import CanonicalModelSettings

    passwords = {}

    class Vault:
        def set_password(self, service, account, value):
            passwords[service, account] = value

        def get_password(self, service, account):
            return passwords.get((service, account))

        def delete_password(self, service, account):
            passwords.pop((service, account))

    monkeypatch.setattr(model_settings, "_vault", Vault)
    source = tmp_path / "config.toml"
    source.write_text('schema_version = 1\n[model]\nname = "openai/old"\n')
    database = tmp_path / "control.db"

    async def initialize():
        control = SQLiteControlStore(database)
        await control.open()
        await control.close()

    asyncio.run(initialize())
    settings = CanonicalModelSettings(source, binding_db=database)
    endpoint = Endpoint.parse("openai/old", "")
    settings.save(endpoint, "old-secret", False, settings.view()["revision"])
    old_reference = load_service_config(source).credential_ref
    with SingleInstanceLock(database.with_suffix(".db.service.lock")):
        settings.save(endpoint, "new-secret", False, settings.view()["revision"])
        assert "old-secret" in passwords.values()
        assert _pending_credentials(database) == (old_reference,)
    settings.cleanup_retired_credentials()
    assert "old-secret" not in passwords.values()
    assert _pending_credentials(database) == ()


def test_failed_save_cannot_retire_other_profiles_current_credential(tmp_path, monkeypatch):
    from src.service import model_settings
    from src.service.control_store import SQLiteControlStore
    from src.service.model_settings import CanonicalModelSettings

    passwords = {}

    class Vault:
        def set_password(self, service, account, value):
            passwords[service, account] = value

        def get_password(self, service, account):
            return passwords.get((service, account))

        def delete_password(self, service, account):
            passwords.pop((service, account))

    monkeypatch.setattr(model_settings, "_vault", Vault)
    shared = tmp_path / "shared"
    shared.mkdir()
    shared_toml = str(shared).replace("\\", "\\\\")
    source_a = tmp_path / "a.toml"
    source_b = tmp_path / "b.toml"
    source_a.write_text(
        f'schema_version = 1\nprofile_id = "alice"\ndata_root = "{shared_toml}"\n'
        '[model]\nname = "openai/a"\n'
    )
    source_b.write_text(
        f'schema_version = 1\nprofile_id = "bob"\ndata_root = "{shared_toml}"\n'
        '[model]\nname = "openai/b"\n'
    )
    database = shared / "control.db"

    async def initialize():
        control = SQLiteControlStore(database)
        await control.open()
        await control.close()

    asyncio.run(initialize())
    alice = CanonicalModelSettings(source_a, binding_db=database)
    bob = CanonicalModelSettings(source_b, binding_db=database)
    endpoint = Endpoint.parse("openai/a", "")
    alice.save(endpoint, "alice-secret", False, alice.view()["revision"])
    old_reference = load_service_config(source_a).credential_ref
    stale = alice.view()["revision"]
    source_a.write_text(source_a.read_text() + "# concurrent edit\n")
    with pytest.raises(ValueError, match="changed"):
        alice.save(endpoint, "replacement", False, stale)
    assert _pending_credentials(database) == (old_reference,)
    bob.cleanup_retired_credentials()
    assert load_service_config(source_a).credential_ref == old_reference
    assert "alice-secret" in passwords.values()
    alice.save(endpoint, "", True, alice.view()["revision"])
    assert "alice-secret" not in passwords.values()
    assert _pending_credentials(database) == ()


def test_remove_preserves_legacy_migration_credential(tmp_path, monkeypatch):
    from src.service import model_settings
    from src.service.model_settings import CanonicalModelSettings

    passwords = {("agent-harness.model.legacy", "api-key"): "legacy-secret"}

    class Vault:
        def get_password(self, service, account):
            return passwords.get((service, account))

        def delete_password(self, service, account):
            passwords.pop((service, account))

    monkeypatch.setattr(model_settings, "_vault", Vault)
    source = tmp_path / "config.toml"
    source.write_text(
        'schema_version = 1\n[model]\nname = "openai/old"\n'
        'credential = "keyring:agent-harness.model.legacy/api-key"\n'
    )
    settings = CanonicalModelSettings(source)
    settings.save(Endpoint.parse("openai/old", ""), "", True, settings.view()["revision"])
    assert load_service_config(source).credential_ref is None
    assert passwords[("agent-harness.model.legacy", "api-key")] == "legacy-secret"


def test_current_deepseek_config_and_credential_survive_service_reopen(tmp_path, monkeypatch):
    from src.desktop.settings import SettingsRepairNeeded, load_settings
    from src.service import model_settings
    from src.service.config import load_service_config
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
    source = tmp_path / "config.toml"
    snapshot = create_default_configuration(source)
    settings = CanonicalModelSettings(source)
    endpoint = Endpoint.parse("deepseek/deepseek-chat", "https://api.deepseek.com")

    settings.save(endpoint, "deepseek-secret", False, snapshot.revision)

    reopened = CanonicalModelSettings(source)
    resolved, origin = reopened.active_preferences()
    current = reopened.view()
    assert origin == "Configuration file"
    assert resolved.endpoint == endpoint
    assert resolved.key == "deepseek-secret"
    assert resolved.source == "System credential store"
    assert current["credential"] == "System credential store"
    assert "deepseek-secret" not in source.read_text(encoding="utf-8")

    passwords.clear()
    with pytest.raises(SettingsRepairNeeded, match="enter a replacement, or remove it"):
        load_settings(load_service_config(source))


def _pending_credentials(database):
    with sqlite3.connect(database) as connection:
        return tuple(
            row[0]
            for row in connection.execute("SELECT credential_ref FROM pending_keyring_deletions")
        )


@pytest.mark.parametrize("original_model", ["openai/old", "gemini/gemini-test"])
def test_run_recovers_original_model_route_after_settings_change(
    tmp_path, monkeypatch, original_model
):
    from src.service.control_store import SQLiteControlStore
    from src.service.model_settings import CanonicalModelSettings

    source = tmp_path / "config.toml"
    source.write_text(
        f'schema_version = 1\n[model]\nname = "{original_model}"\n'
        'api_base = "https://old.example/v1"\n'
        'credential = "env:OLD_MODEL_KEY"\n'
    )
    monkeypatch.setenv("OLD_MODEL_KEY", "old-secret")

    async def scenario():
        control = SQLiteControlStore(tmp_path / "control.db")
        await control.open()
        await control.close()
        first = CanonicalModelSettings(source, binding_db=tmp_path / "control.db")
        async with first.operation():
            first.pin("run-original")
        revision = first.view()["revision"]
        first.save(Endpoint.parse("openai/new", ""), "", False, revision)

        reopened = CanonicalModelSettings(source, binding_db=tmp_path / "control.db")
        async with reopened.operation("run-original"):
            resolved = await reopened.active_model()
            assert resolved.endpoint == Endpoint(original_model, "https://old.example/v1")
            assert resolved.key == "old-secret"
        monkeypatch.delenv("OLD_MODEL_KEY")
        with pytest.raises(ValueError, match="credential"):
            async with CanonicalModelSettings(source, binding_db=tmp_path / "control.db").operation(
                "run-original"
            ):
                pass

    asyncio.run(scenario())
    assert "old-secret" not in (tmp_path / "control.db").read_bytes().decode("latin1")


def test_model_settings_share_canonical_toml_and_refuse_stale_edits(tmp_path, monkeypatch):
    from src.service.model_settings import CanonicalModelSettings

    source = tmp_path / "config.toml"
    source.write_text(
        'schema_version = 1\n[model]\nname = "openai/old"\ncredential = "env:OPENAI_API_KEY"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("OPENAI_API_KEY", "environment-secret")
    settings = CanonicalModelSettings(source)
    before = settings.view()
    assert before["model"] == "openai/old"
    assert before["credential"] == "Environment"
    assert "environment-secret" not in json.dumps(before)
    settings.save(Endpoint.parse("openai/new", ""), "", False, before["revision"])
    assert load_service_config(source).model == "openai/new"
    assert load_service_config(source).credential_ref == "env:OPENAI_API_KEY"
    assert not list(tmp_path.glob("*.json"))
    with pytest.raises(ValueError, match="changed"):
        settings.save(Endpoint.parse("openai/later", ""), "", False, before["revision"])


def test_saved_key_is_referenced_in_toml_and_scoped_to_route(tmp_path, monkeypatch):
    from src.service import model_settings
    from src.service.model_settings import CanonicalModelSettings

    passwords = {}

    class Vault:
        def set_password(self, service, account, value):
            passwords[service, account] = value

        def get_password(self, service, account):
            return passwords.get((service, account))

        def delete_password(self, service, account):
            passwords.pop((service, account), None)

    monkeypatch.setattr(model_settings, "_vault", Vault)
    source = tmp_path / "config.toml"
    source.write_text('schema_version = 1\n[model]\nname = "openai/old"\n')
    settings = CanonicalModelSettings(source)
    settings.save(
        Endpoint.parse("openai/new", "https://model.example/v1"),
        "private",
        False,
        settings.view()["revision"],
    )
    assert "private" not in source.read_text()
    assert load_service_config(source).credential_ref.startswith("keyring:")
    assert settings.active_preferences()[0].key == "private"


def test_custom_endpoint_cannot_be_saved_without_explicit_credential(tmp_path, monkeypatch):
    from src.service.model_settings import CanonicalModelSettings, Endpoint, SettingsError

    source = tmp_path / "config.toml"
    source.write_text('schema_version = 1\n[model]\nname = "openai/gpt-4o-mini"\n')
    monkeypatch.setenv("OPENAI_API_KEY", "cloud-key")
    settings = CanonicalModelSettings(source)
    before = source.read_bytes()

    with pytest.raises(SettingsError, match="custom endpoint"):
        settings.save(
            Endpoint.parse("openai/gpt-4o-mini", "http://127.0.0.1:8767/v1"),
            "",
            False,
            settings.view()["revision"],
        )

    assert source.read_bytes() == before
