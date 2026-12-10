from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest
from src.core.context.model import ModelResponse, ModelToolCall
from src.core.tools.policy import PolicyEffect, ToolPolicyInput
from src.service.capability_config import DockerConfig, MCPServerConfig
from src.service.composition import ServiceDependencies, create_local_service
from src.service.config import LocalServiceConfig, ServicePaths, WorkspaceConfig
from src.service.permissions import (
    PermissionLifetime,
    PermissionRule,
    classify_policy_input,
)


class MCPClient:
    def __init__(self, tool_name: str = "echo") -> None:
        self.tool_name = tool_name
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.closed = False

    async def list_tools(self):
        return [
            {"name": self.tool_name, "description": "Echo input", "inputSchema": {"type": "object"}}
        ]

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return {"content": [{"type": "text", "text": "echoed"}], "isError": False}

    async def aclose(self):
        self.closed = True


def _config(tmp_path: Path, *, skill_root=None, mcp=(), docker=None, workspaces=()):
    return LocalServiceConfig(
        ServicePaths(
            tmp_path / "runs.db",
            tmp_path / "tools.db",
            tmp_path / "control.db",
            tmp_path / "artifacts",
        ),
        "test/model",
        workspaces=workspaces,
        skill_root=skill_root,
        mcp_servers=mcp,
        docker=docker,
    )


def test_service_injects_skill_catalog_and_load_skill(tmp_path):
    skills = tmp_path / "skills"
    (skills / "review").mkdir(parents=True)
    (skills / "review" / "SKILL.md").write_text(
        "---\nname: review\nversion: 1\ndescription: Review code\n---\nCheck edge cases.\n"
    )

    class Model:
        calls = 0

        async def complete(self, request):
            self.calls += 1
            assert "load_skill" in {tool.name for tool in request.tools}
            if self.calls == 1:
                assert any('"name":"review"' in (item.content or "") for item in request.messages)
                return ModelResponse(
                    tool_calls=(ModelToolCall("skill-call", "load_skill", '{"name":"review"}'),)
                )
            assert any("Check edge cases." in (item.content or "") for item in request.messages)
            return ModelResponse("done")

    async def scenario():
        service = await create_local_service(
            _config(tmp_path, skill_root=skills), ServiceDependencies(model=Model())
        )
        try:
            session = await service.create_session()
            result = await service.submit(session.session_id, "review", "submission")
            assert result.final_text == "done"
        finally:
            await service.close()

    asyncio.run(scenario())


def test_service_injects_mcp_tool_and_dispatches_only_after_approval(tmp_path):
    client = MCPClient()

    class Model:
        calls = 0

        async def complete(self, request):
            self.calls += 1
            assert "remote__echo" in {tool.name for tool in request.tools}
            if self.calls == 1:
                return ModelResponse(
                    tool_calls=(ModelToolCall("mcp-call", "remote__echo", '{"message":"hi"}'),)
                )
            return ModelResponse("done")

    async def scenario():
        config = _config(
            tmp_path,
            mcp=(MCPServerConfig("remote", "http", url="https://example.com/mcp"),),
        )
        service = await create_local_service(
            config,
            ServiceDependencies(model=Model(), mcp_client_factory=lambda _source: client),
        )
        try:
            session = await service.create_session()
            waiting = await service.submit(session.session_id, "echo", "submission")
            assert waiting.status.value == "waiting_approval"
            assert client.calls == []
            target_digest = sha256(b'{"message":"hi"}').hexdigest()
            result = await service.decide(
                session.session_id, waiting.run_id.value, "mcp-call", True
            )
            assert result.final_text == "done"
            assert client.calls == [("echo", {"message": "hi"})]
            audit = await service.store.list_audit("default", limit=20)
            assert {item.category for item in audit} >= {"decision", "dispatch", "outcome.success"}
            assert (
                len({item.argument_digest for item in audit if item.tool_name == "remote__echo"})
                == 1
            )
            assert (
                next(item.argument_digest for item in audit if item.tool_name == "remote__echo")
                == target_digest
            )
        finally:
            await service.close()
        assert client.closed

    asyncio.run(scenario())


def test_service_injects_docker_tool_and_dispatches_only_after_approval(tmp_path, monkeypatch):
    from src.adapters.tools.docker import DockerToolGateway

    workspace = tmp_path / "project"
    workspace.mkdir()
    invocations = []

    async def run(_gateway, invocation):
        invocations.append((invocation.command, invocation.cwd))
        return {"exit_code": 0, "stdout": "ok", "stderr": ""}

    monkeypatch.setattr(DockerToolGateway, "_run", run)

    class Model:
        calls = 0

        async def complete(self, request):
            self.calls += 1
            assert "docker_run" in {tool.name for tool in request.tools}
            if self.calls == 1:
                return ModelResponse(
                    tool_calls=(
                        ModelToolCall(
                            "docker-call", "docker_run", json.dumps({"command": "pwd", "cwd": "."})
                        ),
                    )
                )
            return ModelResponse("done")

    async def scenario():
        config = _config(
            tmp_path,
            workspaces=(WorkspaceConfig("project", workspace.resolve()),),
            docker=DockerConfig(
                "project", Path(sys.executable), "example.com/tool@sha256:" + "a" * 64
            ),
        )
        service = await create_local_service(config, ServiceDependencies(model=Model()))
        try:
            session = await service.create_session()
            waiting = await service.submit(session.session_id, "run", "submission")
            assert waiting.status.value == "waiting_approval"
            assert invocations == []
            result = await service.decide(
                session.session_id, waiting.run_id.value, "docker-call", True
            )
            assert result.final_text == "done"
            assert invocations == [("pwd", ".")]
            audit = await service.store.list_audit("default", limit=20)
            docker_audit = [item for item in audit if item.tool_name == "docker_run"]
            assert {item.category for item in docker_audit} >= {
                "decision",
                "dispatch",
                "outcome.success",
            }
            assert {item.argument_digest for item in docker_audit} == {
                sha256(b'{"command":"pwd","cwd":"."}').hexdigest()
            }
        finally:
            await service.close()

    asyncio.run(scenario())


def test_later_deny_rule_blocks_approved_mcp_dispatch(tmp_path):
    client = MCPClient()

    class Model:
        calls = 0

        async def complete(self, request):
            self.calls += 1
            if self.calls == 1:
                return ModelResponse(
                    tool_calls=(ModelToolCall("mcp-call", "remote__echo", '{"message":"hi"}'),)
                )
            return ModelResponse("done")

    async def scenario():
        service = await create_local_service(
            _config(
                tmp_path,
                mcp=(MCPServerConfig("remote", "http", url="https://example.com/mcp"),),
            ),
            ServiceDependencies(model=Model(), mcp_client_factory=lambda _source: client),
        )
        try:
            session = await service.create_session()
            waiting = await service.submit(session.session_id, "echo", "submission")
            assert waiting.current_step is not None
            assert waiting.current_step.tool_call is not None
            call = waiting.current_step.tool_call.request
            target = classify_policy_input(
                ToolPolicyInput(
                    waiting.profile_id,
                    waiting.session_id,
                    waiting.run_id,
                    call.tool_call_id,
                    call.name,
                    call.arguments_json,
                    call.approval_scope,
                    call.workspace_id,
                )
            )
            await service.store.add_rule(
                PermissionRule(
                    "late-deny",
                    "default",
                    PolicyEffect.DENY,
                    PermissionLifetime.ALWAYS,
                    target,
                    "2026-12-08T00:00:00Z",
                )
            )
            result = await service.decide(
                session.session_id, waiting.run_id.value, "mcp-call", True
            )
            assert result.final_text == "done"
            assert client.calls == []
            audit = await service.store.list_audit("default", limit=20)
            assert "dispatch.denied" in {item.category for item in audit}
            assert {item.argument_digest for item in audit if item.tool_name == "remote__echo"} == {
                target.command_digest
            }
        finally:
            await service.close()

    asyncio.run(scenario())


def test_service_rejects_docker_mount_containing_its_data(tmp_path):
    config = _config(
        tmp_path,
        workspaces=(WorkspaceConfig("project", tmp_path.resolve()),),
        docker=DockerConfig("project", Path(sys.executable), "example.com/tool@sha256:" + "a" * 64),
    )

    async def scenario():
        with pytest.raises(ValueError, match="Docker workspace"):
            await create_local_service(config)

    asyncio.run(scenario())


def test_service_rejects_docker_mount_with_hardlink_to_config(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    config_path = tmp_path / "config.toml"
    config_path.write_text("private")
    try:
        os.link(config_path, workspace / "config-alias.toml")
    except OSError:
        pytest.skip("Filesystem does not support hard links")
    config = replace(
        _config(
            tmp_path,
            workspaces=(WorkspaceConfig("project", workspace.resolve()),),
            docker=DockerConfig(
                "project", Path(sys.executable), "example.com/tool@sha256:" + "a" * 64
            ),
        ),
        config_path=config_path,
    )

    async def scenario():
        with pytest.raises(ValueError, match="Docker workspace"):
            await create_local_service(config)

    asyncio.run(scenario())


def test_service_rejects_docker_mount_with_hardlink_to_symlinked_config(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    config_target = tmp_path / "config-target.toml"
    config_target.write_text("private")
    config_link = tmp_path / "config.toml"
    try:
        config_link.symlink_to(config_target)
        os.link(config_target, workspace / "config-alias.toml")
    except OSError:
        pytest.skip("Filesystem does not support links")
    config = replace(
        _config(
            tmp_path,
            workspaces=(WorkspaceConfig("project", workspace.resolve()),),
            docker=DockerConfig(
                "project", Path(sys.executable), "example.com/tool@sha256:" + "a" * 64
            ),
        ),
        config_path=config_link,
    )

    async def scenario():
        with pytest.raises(ValueError, match="Docker workspace"):
            await create_local_service(config)

    asyncio.run(scenario())


def test_project_tool_prefix_avoids_mcp_name_collision(tmp_path):
    client = MCPClient("file_read")
    first = tmp_path / "project"
    first.mkdir()
    config = _config(
        tmp_path,
        workspaces=(WorkspaceConfig("project", first),),
        mcp=(MCPServerConfig("project", "http", url="https://example.com/mcp"),),
    )

    async def scenario():
        service = await create_local_service(
            config, ServiceDependencies(mcp_client_factory=lambda _source: client)
        )
        try:
            assert service._project_registry is not None
            names = {spec.name for spec in service._project_registry.snapshot.specs}
            assert "project__file_read" not in names
            assert len(names) == 6
        finally:
            await service.close()
        assert client.closed

    asyncio.run(scenario())
