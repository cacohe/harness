from __future__ import annotations

import os
import re
import stat
import sys
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from src.core.ids import ProfileId
from src.core.tools.approval import validate_approval_binding
from src.service.capability_config import (
    DockerConfig,
    MCPServerConfig,
    parse_docker,
    parse_mcp_servers,
)

_PATH_DEFAULTS = {
    "run_db": "harness.db",
    "tool_db": "tool-executions.db",
    "control_db": "control.db",
    "artifact_root": "artifacts",
}


def default_config_path() -> Path:
    if sys.platform == "win32":
        root = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
    return root / "harness" / "config.toml"


def default_data_root() -> Path:
    if sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))
    return root / "harness"


@dataclass(frozen=True, slots=True)
class ServicePaths:
    run_db: Path
    tool_db: Path
    control_db: Path
    artifact_root: Path

    def __post_init__(self) -> None:
        databases = (self.run_db, self.tool_db, self.control_db)
        if any(not path.is_absolute() for path in (*databases, self.artifact_root)):
            raise ValueError("Service paths must be absolute")
        if len(set(databases)) != len(databases):
            raise ValueError("Service databases must use distinct paths")
        if any(path.is_relative_to(self.artifact_root) for path in databases):
            raise ValueError("Service databases must be outside the Artifact directory")
        identities = [
            (metadata.st_dev, metadata.st_ino)
            for path in databases
            if (metadata := _metadata(path)) is not None
        ]
        if len(set(identities)) != len(identities):
            raise ValueError("Service databases must use distinct files")


@dataclass(frozen=True, slots=True)
class WorkspaceConfig:
    workspace_id: str
    root: Path

    def __post_init__(self) -> None:
        try:
            validate_approval_binding("workspace", self.workspace_id)
        except ValueError:
            raise ValueError("Invalid workspace identity") from None
        if type(self.root) is not type(Path()) or not self.root.is_absolute():
            raise ValueError("Invalid workspace root")
        metadata = _metadata(self.root)
        if metadata is None or not stat.S_ISDIR(metadata.st_mode) or _is_link(metadata):
            raise ValueError("Invalid workspace root")


@dataclass(frozen=True, slots=True)
class LocalServiceConfig:
    paths: ServicePaths
    model: str
    host: str = "127.0.0.1"
    port: int = 8765
    profile_id: str = "default"
    system_prompt: str = "You are a personal assistant. Ask when a request is unclear."
    max_request_bytes: int = 1_048_576
    max_list_items: int = 128
    event_poll_seconds: float = 0.25
    workspaces: tuple[WorkspaceConfig, ...] = ()
    api_key: str | None = field(default=None, repr=False)
    api_base: str | None = None
    credential_ref: str | None = None
    config_path: Path | None = None
    schema_version: int = 0
    skill_root: Path | None = None
    mcp_servers: tuple[MCPServerConfig, ...] = ()
    docker: DockerConfig | None = None

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version not in (0, 1):
            raise ValueError("Unsupported configuration schema version")
        if self.host != "127.0.0.1":
            raise ValueError("Service host must be 127.0.0.1")
        for name, value, upper in (
            ("port", self.port, 65_535),
            ("max_request_bytes", self.max_request_bytes, 16_777_216),
            ("max_list_items", self.max_list_items, 1_024),
        ):
            if type(value) is not int or not 1 <= value <= upper:
                raise ValueError(f"Invalid {name}")
        ProfileId(self.profile_id)
        for name, content, upper in (
            ("model", self.model, 256),
            ("system_prompt", self.system_prompt, 65_536),
        ):
            if (
                type(content) is not str
                or not content.strip()
                or len(content.encode("utf-8")) > upper
                or "\0" in content
            ):
                raise ValueError(f"Invalid {name}")
        poll = self.event_poll_seconds
        if type(poll) not in (int, float) or not 0.01 <= poll <= 10:
            raise ValueError("Invalid event_poll_seconds")
        if type(self.workspaces) is not tuple or any(
            type(workspace) is not WorkspaceConfig for workspace in self.workspaces
        ):
            raise ValueError("Invalid workspaces")
        if self.skill_root is not None and (
            not isinstance(self.skill_root, Path)
            or not self.skill_root.is_absolute()
            or not self.skill_root.is_dir()
        ):
            raise ValueError("Invalid Skill root")
        if type(self.mcp_servers) is not tuple or any(
            type(server) is not MCPServerConfig for server in self.mcp_servers
        ):
            raise ValueError("Invalid MCP servers")
        if len({server.name for server in self.mcp_servers}) != len(self.mcp_servers):
            raise ValueError("Duplicate MCP server name")
        if self.docker is not None and type(self.docker) is not DockerConfig:
            raise ValueError("Invalid Docker configuration")
        identifiers = [workspace.workspace_id for workspace in self.workspaces]
        roots = [_path_identity(workspace.root) for workspace in self.workspaces]
        if len(set(identifiers)) != len(identifiers) or len(set(roots)) != len(roots):
            raise ValueError("Duplicate workspace")
        if self.credential_ref is not None:
            if type(self.credential_ref) is not str:
                raise ValueError("Invalid credential reference")
            source, separator, identifier = self.credential_ref.partition(":")
            if not separator or not identifier or source not in {"env", "keyring"}:
                raise ValueError("Invalid credential reference")
            if source == "env" and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", identifier) is None:
                raise ValueError("Invalid credential reference")
            if (
                source == "keyring"
                and re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", identifier) is None
            ):
                raise ValueError("Invalid credential reference")
        if self.api_base is not None:
            if type(self.api_base) is not str or len(self.api_base) > 2048:
                raise ValueError("Invalid API base URL")
            try:
                url = urlsplit(self.api_base)
                port = url.port
            except ValueError:
                raise ValueError("Invalid API base URL") from None
            if (
                not url.hostname
                or url.username is not None
                or url.password is not None
                or url.query
                or url.fragment
                or port == 0
                or "\\" in self.api_base
                or any(ord(char) <= 32 for char in self.api_base)
                or not (
                    url.scheme == "https"
                    or url.scheme == "http"
                    and url.hostname in {"localhost", "127.0.0.1", "::1"}
                )
            ):
                raise ValueError("Invalid API base URL")


def default_desktop_config(directory: Path) -> LocalServiceConfig:
    paths = {
        name: _data_path(directory, default, directory=name == "artifact_root")
        for name, default in _PATH_DEFAULTS.items()
    }
    return LocalServiceConfig(ServicePaths(**paths), model="openai/gpt-4o-mini")


def load_service_config(path: Path) -> LocalServiceConfig:
    """Read a TOML configuration without creating directories or files."""
    with path.open("rb") as source:
        data = tomllib.load(source)
    if "schema_version" in data:
        return _load_structured_config(path, data)
    paths = data.pop("paths", {})
    raw_workspaces = data.pop("workspaces", [])
    if data.keys() - (LocalServiceConfig.__dataclass_fields__.keys() - {"api_key", "api_base"}):
        raise ValueError("Unknown service configuration key")
    if "model" not in data:
        raise ValueError("Service model is required")
    if not isinstance(paths, dict) or paths.keys() - _PATH_DEFAULTS.keys():
        raise ValueError("Unknown or invalid service path configuration")
    base = path.absolute().parent
    selected = {
        name: _data_path(base, paths.get(name, default), directory=name == "artifact_root")
        for name, default in _PATH_DEFAULTS.items()
    }
    if type(raw_workspaces) is not list:
        raise ValueError("Invalid workspaces")
    workspaces = tuple(_workspace(base, value) for value in raw_workspaces)
    return LocalServiceConfig(
        paths=ServicePaths(**selected), workspaces=workspaces, config_path=path.absolute(), **data
    )


def _load_structured_config(path: Path, data: dict[str, object]) -> LocalServiceConfig:
    if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError("Unsupported configuration schema version")
    if set(data) - {
        "schema_version",
        "profile_id",
        "data_root",
        "server",
        "model",
        "agent",
        "paths",
    }:
        raise ValueError("Unknown configuration key")
    model = data.get("model")
    server = data.get("server", {})
    agent = data.get("agent", {})
    paths = data.get("paths", {})
    if (
        type(model) is not dict
        or set(model) - {"name", "api_base", "credential"}
        or "name" not in model
        or type(server) is not dict
        or set(server) - {"port", "max_request_bytes", "max_list_items", "event_poll_seconds"}
        or type(agent) is not dict
        or set(agent) - {"system_prompt", "skills_root", "mcp_servers", "docker"}
        or type(paths) is not dict
        or set(paths) - _PATH_DEFAULTS.keys()
    ):
        raise ValueError("Unknown or invalid configuration key")
    base = path.absolute().parent
    root = data.get("data_root", ".")
    if type(root) is not str:
        raise ValueError("Invalid data root")
    data_directory = _data_path(base, str(Path(root).expanduser()), directory=True)
    selected = {
        name: _data_path(
            data_directory, paths.get(name, default), directory=name == "artifact_root"
        )
        for name, default in _PATH_DEFAULTS.items()
    }
    values = {"model": model["name"], "paths": ServicePaths(**selected)}
    if "api_base" in model:
        values["api_base"] = model["api_base"]
    if "credential" in model:
        values["credential_ref"] = model["credential"]
    for name in ("profile_id",):
        if name in data:
            values[name] = data[name]
    values.update(server)
    if "skills_root" in agent:
        values["skill_root"] = _data_path(base, agent["skills_root"], directory=True)
    if "mcp_servers" in agent:
        values["mcp_servers"] = parse_mcp_servers(agent["mcp_servers"])
    if "docker" in agent:
        values["docker"] = parse_docker(agent["docker"])
    if "system_prompt" in agent:
        values["system_prompt"] = agent["system_prompt"]
    return LocalServiceConfig(config_path=path.absolute(), schema_version=1, **values)


def _metadata(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def _data_path(base: Path, value: object, *, directory: bool) -> Path:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError("Invalid service path")
    target = base / value
    for candidate in (*reversed(target.parents), target):
        metadata = _metadata(candidate)
        if metadata is None:
            continue
        if _is_link(metadata):
            raise ValueError("Service paths must not traverse links")
        is_directory = candidate != target or directory
        valid = stat.S_ISDIR if is_directory else stat.S_ISREG
        if not valid(metadata.st_mode):
            raise ValueError("Service path has the wrong file type")
    return target.resolve()


def _workspace(base: Path, value: object) -> WorkspaceConfig:
    if type(value) is not dict or set(value) != {"workspace_id", "root"}:
        raise ValueError("Invalid workspace configuration")
    root = _data_path(base, value["root"], directory=True)
    if not root.is_dir():
        raise ValueError("Invalid workspace root")
    return WorkspaceConfig(value["workspace_id"], root)


def _is_link(metadata: os.stat_result) -> bool:
    return bool(
        stat.S_ISLNK(metadata.st_mode)
        or getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _path_identity(path: Path) -> str:
    return os.path.normcase(unicodedata.normalize("NFC", str(path)))
