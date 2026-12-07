from __future__ import annotations

import os
import stat
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from src.core.ids import ProfileId
from src.core.tools.approval import validate_approval_binding

_PATH_DEFAULTS = {
    "run_db": "harness.db",
    "tool_db": "tool-executions.db",
    "control_db": "control.db",
    "artifact_root": "artifacts",
}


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

    def __post_init__(self) -> None:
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
        identifiers = [workspace.workspace_id for workspace in self.workspaces]
        roots = [_path_identity(workspace.root) for workspace in self.workspaces]
        if len(set(identifiers)) != len(identifiers) or len(set(roots)) != len(roots):
            raise ValueError("Duplicate workspace")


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
    return LocalServiceConfig(paths=ServicePaths(**selected), workspaces=workspaces, **data)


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
