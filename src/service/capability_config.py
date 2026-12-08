"""Validated declarations for opt-in local Agent capabilities."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from src.core.tools.approval import validate_approval_binding

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_IMAGE = re.compile(r"[^\s\x00-\x1f]+@sha256:[0-9a-f]{64}")


@dataclass(frozen=True, slots=True)
class MCPServerConfig:
    name: str
    transport: str
    command: Path | None = None
    args: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    url: str | None = None
    authorization_env: str | None = None

    def __post_init__(self) -> None:
        if type(self.name) is not str or _NAME.fullmatch(self.name) is None:
            raise ValueError("Invalid MCP server name")
        if self.transport == "stdio":
            if (
                not isinstance(self.command, Path)
                or not self.command.is_absolute()
                or not self.command.is_file()
                or self.url is not None
                or self.authorization_env is not None
            ):
                raise ValueError("Invalid stdio MCP server")
        elif self.transport == "http":
            if self.command is not None or self.args or self.env or not _safe_http_url(self.url):
                raise ValueError("Invalid HTTP MCP server")
            if self.authorization_env is not None and not _environment_name(self.authorization_env):
                raise ValueError("Invalid MCP authorization environment variable")
        else:
            raise ValueError("Invalid MCP transport")
        if (
            type(self.args) is not tuple
            or len(self.args) > 64
            or any(type(arg) is not str or "\0" in arg or len(arg) > 4096 for arg in self.args)
            or type(self.env) is not tuple
            or len(self.env) > 32
            or any(
                type(pair) is not tuple
                or len(pair) != 2
                or not _environment_name(pair[0])
                or not _environment_name(pair[1])
                for pair in self.env
            )
            or len({pair[0] for pair in self.env}) != len(self.env)
        ):
            raise ValueError("Invalid MCP arguments or environment")


@dataclass(frozen=True, slots=True)
class DockerConfig:
    workspace_id: str
    executable: Path
    image: str

    def __post_init__(self) -> None:
        try:
            validate_approval_binding("docker", self.workspace_id)
        except ValueError:
            raise ValueError("Invalid Docker workspace ID") from None
        if (
            not isinstance(self.executable, Path)
            or not self.executable.is_absolute()
            or not self.executable.is_file()
            or type(self.image) is not str
            or _IMAGE.fullmatch(self.image) is None
        ):
            raise ValueError("Invalid Docker executable or image")


def parse_mcp_servers(value: object) -> tuple[MCPServerConfig, ...]:
    if type(value) is not list or len(value) > 16:
        raise ValueError("Invalid MCP server list")
    servers: list[MCPServerConfig] = []
    for raw in value:
        if type(raw) is not dict or set(raw) - {
            "name",
            "transport",
            "command",
            "args",
            "env",
            "url",
            "authorization_env",
        }:
            raise ValueError("Invalid MCP server configuration")
        name = raw.get("name")
        transport = raw.get("transport")
        if type(name) is not str or type(transport) is not str:
            raise ValueError("Invalid MCP server name or transport")
        command = raw.get("command")
        if command is not None:
            command = _executable(command)
        args = raw.get("args", [])
        env = raw.get("env", {})
        if type(args) is not list or type(env) is not dict:
            raise ValueError("Invalid MCP arguments or environment")
        servers.append(
            MCPServerConfig(
                name=name,
                transport=transport,
                command=command,
                args=tuple(args),
                env=tuple(sorted(env.items())),
                url=raw.get("url"),
                authorization_env=raw.get("authorization_env"),
            )
        )
    if len({server.name for server in servers}) != len(servers):
        raise ValueError("MCP server names must be unique")
    return tuple(servers)


def parse_docker(value: object) -> DockerConfig:
    if type(value) is not dict or set(value) != {"workspace_id", "executable", "image"}:
        raise ValueError("Invalid Docker configuration")
    return DockerConfig(
        workspace_id=value["workspace_id"],
        executable=_executable(value["executable"]),
        image=value["image"],
    )


def _executable(value: object) -> Path:
    if type(value) is not str or not value or "\0" in value:
        raise ValueError("Executable path must be absolute")
    path = Path(value)
    if not path.is_absolute():
        raise ValueError("Executable path must be absolute")
    try:
        resolved = path.resolve(strict=True)
    except OSError:
        raise ValueError("Executable path does not exist") from None
    if not resolved.is_file():
        raise ValueError("Executable path is not a file")
    return resolved


def _environment_name(value: object) -> bool:
    return type(value) is str and _ENV_NAME.fullmatch(value) is not None


def _safe_http_url(value: object) -> bool:
    if type(value) is not str or len(value) > 2048 or "\\" in value:
        return False
    if any(ord(char) <= 32 for char in value):
        return False
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        return False
    return bool(
        url.hostname
        and url.username is None
        and url.password is None
        and not url.query
        and not url.fragment
        and port != 0
        and (
            url.scheme == "https"
            or url.scheme == "http"
            and url.hostname in {"localhost", "127.0.0.1", "::1"}
        )
    )
