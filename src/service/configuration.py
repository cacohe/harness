"""Canonical, comment-preserving user configuration writes."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

import tomlkit

from src.service.config import LocalServiceConfig, default_data_root, load_service_config
from src.service.instance_lock import SingleInstanceLock


@dataclass(frozen=True, slots=True)
class ConfigurationSnapshot:
    config: LocalServiceConfig
    revision: str
    origin: Path


def create_default_configuration(path: Path) -> ConfigurationSnapshot:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.exists():
        document = tomlkit.document()
        document["schema_version"] = 1
        document["profile_id"] = "default"
        document["data_root"] = str(default_data_root())
        document["server"] = {"port": 8765}
        document["model"] = {
            "name": "openai/gpt-4o-mini",
            "credential": "env:OPENAI_API_KEY",
        }
        with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as output:
            temporary = Path(output.name)
            os.chmod(temporary, 0o600)
            output.write(tomlkit.dumps(document).encode("utf-8"))
            output.flush()
            os.fsync(output.fileno())
        try:
            try:
                os.link(temporary, path)
            except FileExistsError:
                pass
        finally:
            temporary.unlink(missing_ok=True)
    return read_configuration(path)


def read_configuration(path: Path) -> ConfigurationSnapshot:
    content = path.read_bytes()
    return ConfigurationSnapshot(
        load_service_config(path), hashlib.sha256(content).hexdigest(), path.absolute()
    )


def save_model_config(
    path: Path,
    *,
    model: str,
    api_base: str,
    credential_ref: str | None,
    expected_revision: str,
) -> ConfigurationSnapshot:
    path = path.absolute()
    with SingleInstanceLock(path.with_name(f".{path.name}.lock")):
        original = path.read_bytes()
        if hashlib.sha256(original).hexdigest() != expected_revision:
            raise ValueError("Configuration changed since it was read")
        document = tomlkit.parse(original.decode("utf-8"))
        if document.get("schema_version") != 1:
            raise ValueError("Migrate the legacy configuration before editing model settings")
        route = document.get("model")
        if route is None or not hasattr(route, "__setitem__"):
            raise ValueError("Invalid model configuration")
        route["name"] = model
        if api_base:
            route["api_base"] = api_base
        else:
            route.pop("api_base", None)
        if credential_ref:
            route["credential"] = credential_ref
        else:
            route.pop("credential", None)
        replacement = tomlkit.dumps(document).encode("utf-8")
        if len(replacement) > 1_048_576:
            raise ValueError("Configuration file is too large")
        with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as target:
            temporary = Path(target.name)
            os.chmod(temporary, 0o600)
            target.write(replacement)
            target.flush()
            os.fsync(target.fileno())
        try:
            load_service_config(temporary)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return read_configuration(path)
