"""One-time import of legacy model and workspace settings."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

import tomlkit

from src.adapters.tools.workspace_paths import WorkspacePaths
from src.desktop.settings import _vault_account
from src.service.config import LocalServiceConfig, WorkspaceConfig, load_service_config
from src.service.control_store import SQLiteControlStore
from src.service.instance_lock import SingleInstanceLock
from src.service.model_settings import DesktopModelSettings, Endpoint, settings_file


@dataclass(frozen=True, slots=True)
class MigrationPreview:
    model: str
    api_base: str | None
    credential_ref: str | None
    model_source: str
    workspaces: tuple[WorkspaceConfig, ...]
    workspace_source: str


def _desktop_row(config: LocalServiceConfig) -> tuple[str, str | None, str | None, str] | None:
    path = config.paths.control_db
    if not path.exists():
        return None
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if (
            db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='desktop_settings'"
            ).fetchone()
            is None
        ):
            return None
        row = db.execute(
            "SELECT model, api_base, credential, workspaces FROM desktop_settings WHERE profile_id=?",
            (config.profile_id,),
        ).fetchone()
    return row


def _saved_grants(config: LocalServiceConfig) -> tuple[WorkspaceConfig, ...]:
    path = config.paths.control_db
    if not path.exists():
        return ()
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if (
            db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='workspace_grants'"
            ).fetchone()
            is None
        ):
            return ()
        rows = db.execute(
            "SELECT workspace_id, root FROM workspace_grants WHERE profile_id=? ORDER BY workspace_id",
            (config.profile_id,),
        ).fetchall()
    return tuple(WorkspaceConfig(name, Path(root)) for name, root in rows)


def preview_migration(path: Path, *, workbench_path: Path | None = None) -> MigrationPreview:
    config = load_service_config(path)
    if config.schema_version == 1:
        return MigrationPreview(
            config.model,
            config.api_base,
            config.credential_ref,
            "config",
            _saved_grants(config),
            "control",
        )
    row = _desktop_row(config)
    if row is None:
        model, api_base, credential = config.model, config.api_base, None
        workspaces, workspace_source = config.workspaces, "toml"
        model_source = "toml"
    else:
        model, api_base, credential, roots = row
        workspaces = tuple(
            WorkspaceConfig(identifier, Path(root)) for identifier, root in json.loads(roots)
        )
        workspace_source, model_source = "desktop", "desktop"
    for workspace in workspaces:
        WorkspacePaths(workspace)
    credential_ref = (
        f"keyring:agent-harness.desktop-model/{_vault_account(config, model, api_base, credential)}"
        if credential
        else None
    )
    selected = workbench_path or settings_file(config.profile_id)
    if selected.exists():
        values = json.loads(selected.read_text(encoding="utf-8"))
        endpoint = Endpoint.parse(values["model"], values["api_base"])
        model, api_base, model_source = endpoint.model, endpoint.api_base or None, "workbench"
        scope = DesktopModelSettings(selected, model).scope(endpoint)
        credential_ref = f"keyring:agent-harness.model.{scope}/api-key"
    return MigrationPreview(
        model, api_base, credential_ref, model_source, workspaces, workspace_source
    )


def _structured_document(config: LocalServiceConfig, preview: MigrationPreview) -> str:
    document = tomlkit.document()
    document["schema_version"] = 1
    document["profile_id"] = config.profile_id
    root = config.paths.control_db.parent
    document["data_root"] = str(root)
    server = tomlkit.table()
    for name in ("port", "max_request_bytes", "max_list_items", "event_poll_seconds"):
        server[name] = getattr(config, name)
    document["server"] = server
    model = tomlkit.table()
    model["name"] = preview.model
    if preview.api_base:
        model["api_base"] = preview.api_base
    if preview.credential_ref:
        model["credential"] = preview.credential_ref
    document["model"] = model
    agent = tomlkit.table()
    agent["system_prompt"] = config.system_prompt
    document["agent"] = agent
    defaults = {
        "run_db": root / "harness.db",
        "tool_db": root / "tool-executions.db",
        "control_db": root / "control.db",
        "artifact_root": root / "artifacts",
    }
    if any(getattr(config.paths, name) != default for name, default in defaults.items()):
        paths = tomlkit.table()
        for name in defaults:
            paths[name] = str(getattr(config.paths, name))
        document["paths"] = paths
    return tomlkit.dumps(document)


async def migrate_configuration(
    path: Path, *, workbench_path: Path | None = None
) -> MigrationPreview:
    path = path.absolute()
    with SingleInstanceLock(path.with_name(f".{path.name}.lock")):
        config = load_service_config(path)
        preview = preview_migration(path, workbench_path=workbench_path)
        if config.schema_version == 1:
            return preview
        original = path.read_bytes()
        backup = path.with_name(f"{path.name}.bak")
        if backup.exists():
            if backup.read_bytes() != original:
                raise ValueError(
                    "Existing configuration backup differs; resolve it before migration"
                )
        else:
            with NamedTemporaryFile(
                dir=path.parent, prefix=f".{path.name}.backup.", delete=False
            ) as target:
                temporary_backup = Path(target.name)
                os.chmod(temporary_backup, 0o600)
                target.write(original)
                target.flush()
                os.fsync(target.fileno())
            try:
                os.link(temporary_backup, backup)
            finally:
                temporary_backup.unlink(missing_ok=True)
        store = SQLiteControlStore(config.paths.control_db)
        config.paths.control_db.parent.mkdir(parents=True, exist_ok=True)
        await store.open()
        try:
            await store.replace_workspace_grants(config.profile_id, preview.workspaces)
        finally:
            await store.close()
        output = _structured_document(config, preview).encode("utf-8")
        with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as target:
            temporary = Path(target.name)
            os.chmod(temporary, 0o600)
            target.write(output)
            target.flush()
            os.fsync(target.fileno())
        try:
            loaded = load_service_config(temporary)
            if loaded.paths != config.paths or loaded.model != preview.model:
                raise ValueError("Migrated configuration failed validation")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return preview
