"""Desktop settings and legacy override migration."""

from __future__ import annotations

import asyncio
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
    revision: str | None = None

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
    if settings.api_base and not settings.api_key:
        return "Enter an explicit API key for this custom endpoint to repair its configuration."
    provider, _, _ = settings.model.partition("/")
    variable = {
        "openai": "OPENAI_API_KEY",
        "anthropic": "ANTHROPIC_API_KEY",
        "deepseek": "DEEPSEEK_API_KEY",
    }.get(provider)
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
    if config.schema_version == 1 and config.config_path is not None:
        from src.service.configuration import read_configuration
        from src.service.model_settings import CanonicalModelSettings, SettingsError

        snapshot = read_configuration(config.config_path)
        active = snapshot.config
        folders: list[WorkspaceConfig] = []
        notices: list[str] = []
        try:
            resolved, _ = CanonicalModelSettings(config.config_path).active_preferences()
            key = resolved.key
            if active.credential_ref and not key:
                notices.append(
                    "The configured credential is missing. Restore it, enter a replacement, or remove it."
                )
        except SettingsError:
            key = None
            notices.append(
                "Unlock the credential store, enter a replacement, or remove the credential reference."
            )
        if config.paths.control_db.exists():
            with closing(sqlite3.connect(config.paths.control_db)) as db:
                if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='workspace_grants'"
                ).fetchone():
                    rows = db.execute(
                        "SELECT workspace_id, root FROM workspace_grants WHERE profile_id=?",
                        (config.profile_id,),
                    ).fetchall()
                    for identifier, root in rows:
                        try:
                            workspace = WorkspaceConfig(identifier, Path(root))
                            _validate_folder(workspace)
                            folders.append(workspace)
                        except (OSError, ValueError):
                            notices.append(
                                "A saved folder is unavailable. Review authorized folders."
                            )
        candidate = DesktopSettings(
            active.model,
            active.api_base,
            key,
            tuple(folders),
            credential_unavailable=bool(active.credential_ref and key is None),
            revision=snapshot.revision,
        )
        if notices:
            raise SettingsRepairNeeded(candidate, " ".join(notices))
        return candidate
    default = DesktopSettings(config.model, config.api_base, config.api_key, config.workspaces)
    path = config.paths.control_db
    if not path.exists():
        return default
    override = _legacy_grant_override(config)
    with closing(sqlite3.connect(path)) as db:
        db.execute("BEGIN")
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='desktop_settings'"
        ).fetchone():
            return _apply_legacy_override(default, override)
        row = db.execute(
            "SELECT model, api_base, credential, workspaces FROM desktop_settings WHERE profile_id=?",
            (config.profile_id,),
        ).fetchone()
        if row is None:
            return _apply_legacy_override(default, override)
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
        for identifier, root in override if override is not None else json.loads(roots):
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


def _apply_legacy_override(
    settings: DesktopSettings, rows: tuple[tuple[str, str], ...] | None
) -> DesktopSettings:
    if rows is None:
        return settings
    folders = []
    notices = []
    for identifier, root in rows:
        try:
            workspace = WorkspaceConfig(identifier, Path(root))
            _validate_folder(workspace)
            folders.append(workspace)
        except (OSError, ValueError):
            notices.append(
                "A saved folder is unavailable. Review the authorized folders before saving."
            )
    candidate = replace(settings, workspaces=tuple(folders))
    if notices:
        raise SettingsRepairNeeded(candidate, " ".join(dict.fromkeys(notices)))
    return candidate


def _legacy_grant_override(config: LocalServiceConfig) -> tuple[tuple[str, str], ...] | None:
    path = config.paths.control_db
    if not path.exists():
        return None
    with closing(sqlite3.connect(path)) as db:
        if (
            db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='workspace_grant_overrides'"
            ).fetchone()
            is None
        ):
            return None
        if (
            db.execute(
                "SELECT 1 FROM workspace_grant_overrides WHERE profile_id=?", (config.profile_id,)
            ).fetchone()
            is None
        ):
            return None
        rows = db.execute(
            "SELECT workspace_id, root FROM workspace_grants WHERE profile_id=? ORDER BY workspace_id",
            (config.profile_id,),
        ).fetchall()
    return tuple((identifier, root) for identifier, root in rows)


def save_settings(
    config: LocalServiceConfig, settings: DesktopSettings, *, vault: Vault | None = None
) -> None:
    if config.schema_version == 1 and config.config_path is not None:
        from src.service.configuration import read_configuration
        from src.service.control_store import SQLiteControlStore
        from src.service.model_settings import CanonicalModelSettings, Endpoint, SettingsError

        active = read_configuration(config.config_path).config
        settings.apply(config)
        if settings.revision is None:
            raise RuntimeError("Reload settings before saving.")
        model_settings = CanonicalModelSettings(
            config.config_path, binding_db=config.paths.control_db
        )
        try:
            prior_key = model_settings.active_preferences()[0].key
        except SettingsError:
            prior_key = None

        async def replace_grants(grants: tuple[WorkspaceConfig, ...]) -> None:
            config.paths.control_db.parent.mkdir(parents=True, exist_ok=True)
            store = SQLiteControlStore(config.paths.control_db)
            await store.open()
            try:
                await store.replace_workspace_grants(config.profile_id, grants)
            finally:
                await store.close()

        def existing_grants() -> list[tuple[str, str]]:
            if not config.paths.control_db.exists():
                return []
            with closing(sqlite3.connect(config.paths.control_db)) as db:
                if (
                    db.execute(
                        "SELECT 1 FROM sqlite_master WHERE name='workspace_grants'"
                    ).fetchone()
                    is None
                ):
                    return []
                return db.execute(
                    "SELECT workspace_id, root FROM workspace_grants WHERE profile_id=?",
                    (config.profile_id,),
                ).fetchall()

        def restore_grants(grants: list[tuple[str, str]]) -> None:
            with closing(sqlite3.connect(config.paths.control_db)) as db, db:
                db.execute("DELETE FROM workspace_grants WHERE profile_id=?", (config.profile_id,))
                db.executemany(
                    "INSERT INTO workspace_grants (profile_id, workspace_id, root) "
                    "VALUES (?, ?, ?)",
                    ((config.profile_id, identifier, root) for identifier, root in grants),
                )

        try:
            old_grants = existing_grants()
            asyncio.run(replace_grants(settings.workspaces))
            try:
                model_settings.save(
                    Endpoint(settings.model, settings.api_base or ""),
                    ""
                    if (
                        settings.api_key == prior_key
                        and settings.model.partition("/")[0] == active.model.partition("/")[0]
                        and settings.api_base == active.api_base
                    )
                    else settings.api_key or "",
                    settings.api_key is None and active.credential_ref is not None,
                    settings.revision,
                )
            except BaseException:
                restore_grants(old_grants)
                raise
        except (OSError, ValueError) as error:
            raise RuntimeError(str(error)) from None
        return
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
            override = (
                db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='workspace_grant_overrides'"
                ).fetchone()
                is not None
                and db.execute(
                    "SELECT 1 FROM workspace_grant_overrides WHERE profile_id=?",
                    (config.profile_id,),
                ).fetchone()
                is not None
            )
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
            if override:
                from src.service.control_store import timestamp

                old_ids = {
                    row[0]
                    for row in db.execute(
                        "SELECT workspace_id FROM workspace_grants WHERE profile_id=?",
                        (config.profile_id,),
                    )
                }
                new_ids = {w.workspace_id for w in settings.workspaces}
                for workspace in settings.workspaces:
                    db.execute(
                        "INSERT INTO workspace_grant_history (profile_id, workspace_id, root) "
                        "VALUES (?, ?, ?) ON CONFLICT(profile_id, root) DO NOTHING",
                        (config.profile_id, workspace.workspace_id, str(workspace.root)),
                    )
                    retained = db.execute(
                        "SELECT workspace_id FROM workspace_grant_history WHERE profile_id=? AND root=?",
                        (config.profile_id, str(workspace.root)),
                    ).fetchone()
                    if retained != (workspace.workspace_id,):
                        raise ValueError("Project identity conflicts with retained grant")
                db.execute("DELETE FROM workspace_grants WHERE profile_id=?", (config.profile_id,))
                db.executemany(
                    "INSERT INTO workspace_grants (profile_id, workspace_id, root) VALUES (?, ?, ?)",
                    ((config.profile_id, w.workspace_id, str(w.root)) for w in settings.workspaces),
                )
                for identifier in old_ids - new_ids:
                    db.execute(
                        "UPDATE permission_rules SET revoked_at=? WHERE profile_id=? "
                        "AND workspace_id=? AND revoked_at IS NULL",
                        (timestamp(), config.profile_id, identifier),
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
