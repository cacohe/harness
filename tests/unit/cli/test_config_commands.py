from __future__ import annotations

import json
import sys

from src.cli.main import app
from typer.testing import CliRunner


def test_config_show_reports_effective_values_and_their_source(tmp_path):
    source = tmp_path / "config.toml"
    source.write_text(
        'schema_version = 1\nprofile_id = "team"\n'
        '[model]\nname = "openai/test"\ncredential = "env:OPENAI_API_KEY"\n',
        encoding="utf-8",
    )
    result = CliRunner().invoke(
        app, ["--json", "--config", str(source), "config", "show", "--origin"]
    )
    assert result.exit_code == 0, result.exception
    values = json.loads(result.output)
    assert values["model"]["value"] == "openai/test"
    assert values["model"]["origin"] == str(source)
    assert values["credential"]["value"] == "env:OPENAI_API_KEY"
    assert values["profile_id"]["value"] == "team"


def test_config_show_lists_optional_capabilities_without_secret_values(tmp_path):
    skills = tmp_path / "skills"
    skills.mkdir()
    source = tmp_path / "config.toml"
    source.write_text(
        'schema_version = 1\n[model]\nname = "openai/test"\n'
        '[agent]\nskills_root = "skills"\n'
        '[[agent.mcp_servers]]\nname = "remote"\ntransport = "http"\n'
        'url = "https://example.com/mcp"\nauthorization_env = "MCP_TOKEN"\n'
        '[agent.docker]\nworkspace_id = "project"\n'
        f"executable = {json.dumps(sys.executable)}\n"
        'image = "example.com/tool@sha256:' + "a" * 64 + '"\n'
    )

    result = CliRunner().invoke(
        app, ["--json", "--config", str(source), "config", "show", "--origin"]
    )

    assert result.exit_code == 0, result.exception
    values = json.loads(result.output)
    assert values["skills_root"] == {"value": str(skills), "origin": str(source)}
    assert values["mcp_servers"]["value"] == [
        {"name": "remote", "transport": "http", "url": "https://example.com/mcp"}
    ]
    assert values["docker"]["value"] == {
        "workspace_id": "project",
        "image": "example.com/tool@sha256:" + "a" * 64,
    }
    assert "MCP_TOKEN" not in result.output


def test_config_show_reports_data_root_even_with_run_database_override(tmp_path):
    source = tmp_path / "config.toml"
    source.write_text(
        'schema_version = 1\ndata_root = "data"\n[model]\nname = "openai/test"\n'
        '[paths]\nrun_db = "elsewhere/harness.db"\n'
    )
    result = CliRunner().invoke(app, ["--json", "--config", str(source), "config", "show"])
    assert result.exit_code == 0, result.exception
    assert json.loads(result.output)["data_root"] == str(tmp_path / "data")


def test_config_show_includes_limits_prompt_and_storage_path_origins(tmp_path):
    source = tmp_path / "config.toml"
    source.write_text(
        'schema_version = 1\ndata_root = "data"\n'
        "[server]\nmax_list_items = 64\n"
        '[model]\nname = "openai/test"\n'
        '[agent]\nsystem_prompt = "Review code."\n'
        '[paths]\nrun_db = "runs.db"\n'
    )
    result = CliRunner().invoke(
        app, ["--json", "--config", str(source), "config", "show", "--origin"]
    )
    assert result.exit_code == 0, result.exception
    values = json.loads(result.output)
    assert values["max_list_items"] == {"value": 64, "origin": str(source)}
    assert values["max_request_bytes"]["origin"] == "built-in default"
    assert values["system_prompt"] == {"value": "Review code.", "origin": str(source)}
    assert values["run_db"]["value"] == str(tmp_path / "data" / "runs.db")
    assert values["run_db"]["origin"] == str(source)
    assert values["tool_db"]["origin"] == "built-in default"


def test_migrate_dry_run_reports_changes_without_writing(tmp_path):
    source = tmp_path / "harness.toml"
    source.write_text('model = "openai/legacy"\n', encoding="utf-8")
    result = CliRunner().invoke(
        app, ["--json", "--config", str(source), "config", "migrate", "--dry-run"]
    )
    assert result.exit_code == 0, result.exception
    values = json.loads(result.output)
    assert values["model"] == "openai/legacy"
    assert values["model_source"] == "toml"
    assert source.read_text() == 'model = "openai/legacy"\n'
    assert not (tmp_path / "control.db").exists()
    assert not (tmp_path / "harness.toml.bak").exists()


def test_migrate_command_writes_canonical_config_and_backup(tmp_path):
    from src.service.config import load_service_config

    source = tmp_path / "harness.toml"
    source.write_text('model = "openai/legacy"\n', encoding="utf-8")
    result = CliRunner().invoke(app, ["--json", "--config", str(source), "config", "migrate"])
    assert result.exit_code == 0, result.exception
    assert json.loads(result.output)["model"] == "openai/legacy"
    assert load_service_config(source).schema_version == 1
    assert (tmp_path / "harness.toml.bak").read_text() == 'model = "openai/legacy"\n'


def test_workspace_cli_uses_control_database_for_structured_config(tmp_path):
    source = tmp_path / "config.toml"
    source.write_text('schema_version = 1\n[model]\nname = "test/model"\n')
    root = tmp_path / "project"
    root.mkdir()
    base = ["--json", "--config", str(source), "workspace"]
    added = CliRunner().invoke(app, [*base, "add", "project", str(root)])
    assert added.exit_code == 0, added.exception
    listed = CliRunner().invoke(app, [*base, "list"])
    assert json.loads(listed.output) == [{"workspace_id": "project", "root": str(root)}]
    shown = CliRunner().invoke(
        app, ["--json", "--config", str(source), "config", "show", "--origin"]
    )
    effective = json.loads(shown.output)
    assert effective["workspaces"]["value"] == [{"workspace_id": "project", "root": str(root)}]
    assert effective["workspaces"]["origin"] == str(tmp_path / "control.db")
    assert effective["port"]["origin"] == "built-in default"
    assert "workspaces" not in source.read_text()
    removed = CliRunner().invoke(app, [*base, "remove", "project"])
    assert removed.exit_code == 0, removed.exception
    assert json.loads(CliRunner().invoke(app, [*base, "list"]).output) == []


def test_first_desktop_launch_creates_shared_user_config(tmp_path, monkeypatch):
    from src.service.config import load_service_config

    config_home = tmp_path / "config-home"
    data_home = tmp_path / "data-home"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_home))
    monkeypatch.setenv("XDG_DATA_HOME", str(data_home))
    monkeypatch.setenv("APPDATA", str(config_home))
    monkeypatch.setenv("LOCALAPPDATA", str(data_home))
    monkeypatch.setenv("OPENAI_API_KEY", "environment-key")
    monkeypatch.chdir(tmp_path)
    observed = []

    async def run(config, launcher):
        observed.append(config)
        return True

    monkeypatch.setattr("src.cli.main.desktop_launcher", lambda: object())
    monkeypatch.setattr("src.cli.main.run_desktop", run)
    result = CliRunner().invoke(app, ["desktop"])
    assert result.exit_code == 0, result.exception
    source = config_home / "harness" / "config.toml"
    assert source.exists()
    saved = load_service_config(source)
    assert saved.schema_version == 1
    assert saved.paths.run_db == data_home / "harness" / "harness.db"
    assert observed[0].workspaces == ()


def test_explicit_missing_config_path_is_not_created(tmp_path, monkeypatch):
    source = tmp_path / "missing.toml"
    monkeypatch.setattr("src.cli.main.desktop_launcher", lambda: object())
    result = CliRunner().invoke(app, ["--config", str(source), "desktop"])
    assert result.exit_code == 1
    assert not source.exists()
