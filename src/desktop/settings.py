"""Desktop-only overrides. The control database contains opaque credential references."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from contextlib import closing, suppress
from dataclasses import dataclass, field, replace
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit
from uuid import uuid4

from src.adapters.model.litellm import LiteLLMModelGateway
from src.adapters.tools.workspace_paths import WorkspacePaths
from src.core.context.model import ModelMessage, ModelRequest, ModelRole
from src.service.config import LocalServiceConfig, WorkspaceConfig

_SERVICE = "agent-harness.desktop-model"


class Vault(Protocol):
    def get_password(self, service: str, username: str) -> str | None: ...
    def set_password(self, service: str, username: str, password: str) -> None: ...
    def delete_password(self, service: str, username: str) -> None: ...


def _system_vault() -> Vault:
    # Explicitly select a native backend (no plaintext third-party fallback).
    if sys.platform == "win32":
        return import_module("keyring.backends.Windows").WinVaultKeyring()
    if sys.platform == "darwin":
        return import_module("keyring.backends.macOS").Keyring()
    return import_module("keyring.backends.SecretService").Keyring()


def _vault_account(
    config: LocalServiceConfig, model: str, endpoint: str | None, reference: str
) -> str:
    # A copied control database or a different endpoint must require its own credential.
    binding = [
        os.path.normcase(str(config.paths.control_db.resolve())),
        config.profile_id,
        model,
        endpoint,
        reference,
    ]
    return sha256(json.dumps(binding).encode()).hexdigest()


def _validate_folder(workspace: WorkspaceConfig) -> None:
    if not workspace.root.is_dir():
        raise ValueError(
            "A workspace folder is unavailable. Remove it or choose an existing folder."
        )
    if workspace.root != workspace.root.resolve():
        raise ValueError("Workspace paths must not traverse links.")
    WorkspacePaths(workspace)


@dataclass(frozen=True, slots=True)
class DesktopSettings:
    model: str
    api_base: str | None
    api_key: str | None = field(repr=False)
    workspaces: tuple[WorkspaceConfig, ...]
    credential_unavailable: bool = False

    def _validate_provider(self) -> None:
        if self.credential_unavailable:
            raise ValueError(
                "Replace or explicitly remove the unavailable credential, or cancel and unlock the credential store."
            )
        if self.api_key is not None and (
            not self.api_key.strip()
            or len(self.api_key.encode()) > 16_384
            or any(ord(c) < 32 for c in self.api_key)
        ):
            raise ValueError("Invalid API key.")
        if self.api_base is None:
            return
        try:
            url = urlsplit(self.api_base)
            port = url.port
        except ValueError:
            raise ValueError("Enter a valid provider endpoint URL.") from None
        if (
            len(self.api_base) > 4096
            or any(c.isspace() for c in self.api_base)
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or port == 0
            or not (
                url.scheme == "https"
                or (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"})
            )
        ):
            raise ValueError("Use an HTTPS endpoint or a loopback HTTP endpoint.")
        if self.api_key is None:
            raise ValueError(
                "Enter an explicit key for a custom endpoint. For a keyless local provider, enter 'local'."
            )

    def apply(self, config: LocalServiceConfig) -> LocalServiceConfig:
        self._validate_provider()
        for workspace in self.workspaces:
            _validate_folder(workspace)
        return replace(
            config,
            model=self.model,
            api_base=self.api_base,
            api_key=self.api_key,
            workspaces=self.workspaces,
        )


class SettingsRepairNeeded(RuntimeError):
    def __init__(self, candidate: DesktopSettings, notice: str) -> None:
        super().__init__(notice)
        self.candidate = candidate


def missing_key_notice(settings: DesktopSettings) -> str | None:
    provider, _, _ = settings.model.partition("/")
    variable = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}.get(provider)
    if variable and not settings.api_key and not os.environ.get(variable):
        return f"Enter a provider API key, set {variable}, or choose another model."
    return None


async def check_connection(settings: DesktopSettings) -> None:
    settings._validate_provider()
    gateway = LiteLLMModelGateway(
        settings.model,
        api_key=settings.api_key,
        api_base=settings.api_base,
        max_output_tokens=32,
        timeout_seconds=15,
    )
    await gateway.complete(ModelRequest((ModelMessage(ModelRole.USER, "Reply OK."),)))


def load_settings(config: LocalServiceConfig, *, vault: Vault | None = None) -> DesktopSettings:
    default = DesktopSettings(config.model, config.api_base, config.api_key, config.workspaces)
    path = config.paths.control_db
    if not path.exists():
        return default
    with closing(sqlite3.connect(path)) as db:
        db.execute("BEGIN")
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='desktop_settings'"
        ).fetchone():
            return default
        row = db.execute(
            "SELECT model, api_base, credential, workspaces FROM desktop_settings WHERE profile_id=?",
            (config.profile_id,),
        ).fetchone()
        if row is None:
            return default
        model, endpoint, credential, roots = row
        notices = []
        key = None
        if credential:
            try:
                key = (vault or _system_vault()).get_password(
                    _SERVICE, _vault_account(config, model, endpoint, credential)
                )
            except Exception:
                pass
            if key is None:
                notices.append(
                    "Cannot retrieve the stored API key. Unlock the credential store or enter a replacement."
                )
        folders = []
        for identifier, root in json.loads(roots):
            try:
                workspace = WorkspaceConfig(identifier, Path(root))
                _validate_folder(workspace)
                folders.append(workspace)
            except (OSError, ValueError):
                notices.append(
                    "A saved folder is unavailable. Review the authorized folders before saving."
                )
        candidate = DesktopSettings(
            model, endpoint, key, tuple(folders), bool(credential and key is None)
        )
        if notices:
            raise SettingsRepairNeeded(candidate, " ".join(dict.fromkeys(notices)))
        return candidate


def save_settings(
    config: LocalServiceConfig, settings: DesktopSettings, *, vault: Vault | None = None
) -> None:
    settings.apply(config)
    path = config.paths.control_db
    path.parent.mkdir(parents=True, exist_ok=True)
    roots = json.dumps([(w.workspace_id, str(w.root)) for w in settings.workspaces])
    credential = None
    account = None
    old = None
    try:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS desktop_settings (
                profile_id TEXT PRIMARY KEY, model TEXT NOT NULL, api_base TEXT,
                credential TEXT, workspaces TEXT NOT NULL)""")
            row = db.execute(
                "SELECT model, api_base, credential FROM desktop_settings WHERE profile_id=?",
                (config.profile_id,),
            ).fetchone()
            old = _vault_account(config, *row) if row and row[2] else None
            if settings.api_key:
                vault = vault or _system_vault()
                credential = uuid4().hex
                account = _vault_account(config, settings.model, settings.api_base, credential)
                vault.set_password(_SERVICE, account, settings.api_key)
            db.execute(
                """INSERT OR REPLACE INTO desktop_settings
                (profile_id, model, api_base, credential, workspaces) VALUES (?,?,?,?,?)""",
                (config.profile_id, settings.model, settings.api_base, credential, roots),
            )
    except Exception:
        if account and vault:
            with suppress(Exception):
                vault.delete_password(_SERVICE, account)
        raise RuntimeError(
            "Could not save desktop settings. Check storage and OS credential access."
        ) from None
    if old:
        with suppress(Exception):
            (vault or _system_vault()).delete_password(_SERVICE, old)
