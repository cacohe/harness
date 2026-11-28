import pytest


def test_load_service_config_resolves_paths_against_config_file(tmp_path):
    from src.service.config import load_service_config

    config_file = tmp_path / "agent.toml"
    config_file.write_text('model = "test/model"\n[paths]\nrun_db = "data/custom.db"\n')
    config = load_service_config(config_file)
    assert (config.host, config.port) == ("127.0.0.1", 8765)
    assert config.paths.run_db == tmp_path / "data" / "custom.db"
    assert config.paths.tool_db == tmp_path / "tool-executions.db"
    assert config.paths.control_db == tmp_path / "control.db"
    assert config.paths.artifact_root == tmp_path / "artifacts"
    assert config.workspaces == ()


@pytest.mark.parametrize(
    ("config", "error"),
    [
        ('host = "0.0.0.0"', "host"),
        ('[paths]\nrun_db = "control.db"', "distinct"),
        ('unknown = "value"', "Unknown"),
        ("max_request_bytes = 0", "max_request_bytes"),
        ("max_list_items = 10001", "max_list_items"),
    ],
)
def test_load_service_config_rejects_invalid_settings(tmp_path, config, error):
    from src.service.config import load_service_config

    config_file = tmp_path / "agent.toml"
    config_file.write_text('model = "test/model"\n' + config)
    with pytest.raises(ValueError, match=error):
        load_service_config(config_file)


def test_load_service_config_resolves_multiple_explicit_workspaces(tmp_path):
    from src.service.config import WorkspaceConfig, load_service_config

    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    config_file = tmp_path / "agent.toml"
    config_file.write_text(
        'model = "test/model"\n'
        '[[workspaces]]\nworkspace_id = "one"\nroot = "one"\n'
        '[[workspaces]]\nworkspace_id = "two"\nroot = "two"\n'
    )

    config = load_service_config(config_file)

    assert config.workspaces == (
        WorkspaceConfig("one", (tmp_path / "one").resolve()),
        WorkspaceConfig("two", (tmp_path / "two").resolve()),
    )


@pytest.mark.parametrize(
    "body",
    [
        '[[workspaces]]\nworkspace_id = "same"\nroot = "one"\n'
        '[[workspaces]]\nworkspace_id = "same"\nroot = "two"\n',
        '[[workspaces]]\nworkspace_id = "one"\nroot = "one"\n'
        '[[workspaces]]\nworkspace_id = "two"\nroot = "one"\n',
        '[[workspaces]]\nworkspace_id = "missing"\nroot = "missing"\n',
    ],
)
def test_load_service_config_rejects_duplicate_or_missing_workspace_roots(tmp_path, body):
    from src.service.config import load_service_config

    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    config_file = tmp_path / "agent.toml"
    config_file.write_text('model = "test/model"\n' + body)

    with pytest.raises(ValueError, match="workspace"):
        load_service_config(config_file)
