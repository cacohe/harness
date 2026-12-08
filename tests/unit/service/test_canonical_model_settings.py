from __future__ import annotations

import asyncio
import json

import pytest
from src.service.config import load_service_config
from src.service.model_settings import Endpoint


@pytest.mark.parametrize("original_model", ["openai/old", "gemini/gemini-test"])
def test_run_recovers_original_model_route_after_settings_change(
    tmp_path, monkeypatch, original_model
):
    from src.service.control_store import SQLiteControlStore
    from src.service.model_settings import CanonicalModelSettings

    source = tmp_path / "config.toml"
    source.write_text(f'schema_version = 1\n[model]\nname = "{original_model}"\n'
                      'api_base = "https://old.example/v1"\n'
                      'credential = "env:OLD_MODEL_KEY"\n')
    monkeypatch.setenv("OLD_MODEL_KEY", "old-secret")
    async def scenario():
        control = SQLiteControlStore(tmp_path / "control.db")
        await control.open()
        await control.close()
        first = CanonicalModelSettings(source, binding_db=tmp_path / "control.db")
        async with first.operation():
            first.pin("run-original")
        revision = first.view()["revision"]
        first.save(Endpoint.parse("openai/new", "https://new.example/v1"), "", False, revision)

        reopened = CanonicalModelSettings(source, binding_db=tmp_path / "control.db")
        async with reopened.operation("run-original"):
            resolved = await reopened.active_model()
            assert resolved.endpoint == Endpoint(original_model, "https://old.example/v1")
            assert resolved.key == "old-secret"
        monkeypatch.delenv("OLD_MODEL_KEY")
        with pytest.raises(ValueError, match="credential"):
            async with CanonicalModelSettings(
                source, binding_db=tmp_path / "control.db"
            ).operation("run-original"):
                pass

    asyncio.run(scenario())
    assert "old-secret" not in (tmp_path / "control.db").read_bytes().decode("latin1")


def test_model_settings_share_canonical_toml_and_refuse_stale_edits(tmp_path, monkeypatch):
    from src.service.model_settings import CanonicalModelSettings

    source = tmp_path / "config.toml"
    source.write_text(
        'schema_version = 1\n[model]\nname = "openai/old"\n'
        'credential = "env:OPENAI_API_KEY"\n',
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
    settings.save(Endpoint.parse("openai/new", "https://model.example/v1"), "private", False,
                  settings.view()["revision"])
    assert "private" not in source.read_text()
    assert load_service_config(source).credential_ref.startswith("keyring:")
    assert settings.active_preferences()[0].key == "private"
