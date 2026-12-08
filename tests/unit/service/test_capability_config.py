import json
import sys

import pytest
from src.service.config import load_service_config


def test_structured_config_accepts_explicit_optional_capabilities(tmp_path):
    skills = tmp_path / "skills"
    skills.mkdir()
    source = tmp_path / "config.toml"
    source.write_text(
        'schema_version = 1\n[model]\nname = "openai/test"\n'
        '[agent]\nskills_root = "skills"\n'
        '[[agent.mcp_servers]]\nname = "local"\ntransport = "stdio"\n'
        f'command = {json.dumps(sys.executable)}\nargs = ["server.py"]\n'
        'env = { API_KEY = "MCP_API_KEY" }\n'
        '[[agent.mcp_servers]]\nname = "remote"\ntransport = "http"\n'
        'url = "https://example.com/mcp"\nauthorization_env = "MCP_TOKEN"\n'
        '[agent.docker]\nworkspace_id = "project"\n'
        f"executable = {json.dumps(sys.executable)}\n"
        'image = "example.com/tool@sha256:' + "a" * 64 + '"\n',
        encoding="utf-8",
    )

    config = load_service_config(source)

    assert config.skill_root == skills.resolve()
    assert [(item.name, item.transport) for item in config.mcp_servers] == [
        ("local", "stdio"),
        ("remote", "http"),
    ]
    assert config.mcp_servers[0].env == (("API_KEY", "MCP_API_KEY"),)
    assert config.mcp_servers[1].authorization_env == "MCP_TOKEN"
    assert config.docker is not None and config.docker.workspace_id == "project"


def test_optional_capabilities_are_disabled_without_configuration(tmp_path):
    source = tmp_path / "config.toml"
    source.write_text('schema_version = 1\n[model]\nname = "openai/test"\n')

    config = load_service_config(source)

    assert config.skill_root is None
    assert config.mcp_servers == ()
    assert config.docker is None


@pytest.mark.parametrize(
    "extra",
    [
        '[[agent.mcp_servers]]\nname = "remote"\ntransport = "http"\nurl = "http://example.com/mcp"\n',
        '[[agent.mcp_servers]]\nname = "same"\ntransport = "http"\nurl = "https://example.com/mcp"\n'
        '[[agent.mcp_servers]]\nname = "same"\ntransport = "http"\nurl = "https://example.com/other"\n',
        '[[agent.mcp_servers]]\nname = "local"\ntransport = "stdio"\ncommand = "relative"\n',
        '[agent.docker]\nworkspace_id = "project"\nexecutable = "relative"\n'
        'image = "example.com/tool@sha256:' + "a" * 64 + '"\n',
        '[agent]\nskills_root = "missing"\n',
    ],
)
def test_optional_capability_config_rejects_invalid_sources(tmp_path, extra):
    source = tmp_path / "config.toml"
    source.write_text('schema_version = 1\n[model]\nname = "openai/test"\n' + extra)

    with pytest.raises(ValueError):
        load_service_config(source)
