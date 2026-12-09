from __future__ import annotations

import pytest


def test_default_configuration_does_not_require_an_unset_openai_environment_key(
    tmp_path, monkeypatch
):
    from src.service.configuration import create_default_configuration

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    source = tmp_path / "config.toml"

    snapshot = create_default_configuration(source)

    assert snapshot.config.credential_ref is None
    assert "credential" not in source.read_text(encoding="utf-8")


def test_structured_config_uses_one_data_root_and_explicit_credential_reference(tmp_path):
    from src.service.config import load_service_config

    source = tmp_path / "config.toml"
    source.write_text(
        'schema_version = 1\nprofile_id = "personal"\ndata_root = "data"\n'
        "[server]\nport = 9123\n"
        '[model]\nname = "openai/gpt-4o-mini"\ncredential = "env:OPENAI_API_KEY"\n'
        '[agent]\nsystem_prompt = "Review code carefully."\n',
        encoding="utf-8",
    )

    config = load_service_config(source)

    assert config.model == "openai/gpt-4o-mini"
    assert config.credential_ref == "env:OPENAI_API_KEY"
    assert config.paths.run_db == tmp_path / "data" / "harness.db"
    assert config.paths.control_db == tmp_path / "data" / "control.db"
    assert config.port == 9123
    assert config.system_prompt == "Review code carefully."


def test_structured_config_rejects_inline_secret_and_workspace_grants(tmp_path):
    from src.service.config import load_service_config

    source = tmp_path / "config.toml"
    source.write_text(
        'schema_version = 1\n[model]\nname = "openai/test"\napi_key = "secret"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Unknown|secret"):
        load_service_config(source)

    source.write_text(
        'schema_version = 1\n[model]\nname = "openai/test"\n'
        '[[workspaces]]\nworkspace_id = "src"\nroot = "."\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Unknown|workspace"):
        load_service_config(source)


@pytest.mark.parametrize(
    "field",
    [
        "api_base = 12",
        'api_base = "https://user:pass@example.com"',
        'credential = "env:9INVALID"',
        'credential = "keyring:missing-account"',
        'credential = "env:HAS SPACE"',
    ],
)
def test_structured_config_rejects_invalid_model_fields(tmp_path, field):
    from src.service.config import load_service_config

    source = tmp_path / "config.toml"
    source.write_text(f'schema_version = 1\n[model]\nname = "openai/test"\n{field}\n')
    with pytest.raises(ValueError):
        load_service_config(source)


def test_model_update_preserves_comments_and_rejects_stale_revision(tmp_path):
    from src.service.configuration import read_configuration, save_model_config

    source = tmp_path / "config.toml"
    source.write_text(
        '# My local settings\nschema_version = 1\n[model]\nname = "openai/old" # chosen model\n',
        encoding="utf-8",
    )
    before = read_configuration(source)
    after = save_model_config(
        source,
        model="openai/new",
        api_base="https://example.test/v1",
        credential_ref="env:OPENAI_API_KEY",
        expected_revision=before.revision,
    )
    text = source.read_text(encoding="utf-8")
    assert "# My local settings" in text
    assert "# chosen model" in text
    assert 'name = "openai/new"' in text
    assert after.revision != before.revision
    with pytest.raises(ValueError, match="changed"):
        save_model_config(
            source,
            model="openai/another",
            api_base="",
            credential_ref="env:OPENAI_API_KEY",
            expected_revision=before.revision,
        )
    assert source.read_text(encoding="utf-8") == text
