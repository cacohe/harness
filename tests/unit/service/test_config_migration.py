from __future__ import annotations

import asyncio
import json

from src.desktop.settings import DesktopSettings, save_settings
from src.service.config import WorkspaceConfig, load_service_config
from src.service.control_store import SQLiteControlStore


def test_migration_previews_precedence_then_moves_model_and_grants_once(tmp_path):
    old = tmp_path / "toml-project"
    native = tmp_path / "native-project"
    old.mkdir()
    native.mkdir()
    source = tmp_path / "harness.toml"
    source.write_text(
        'model = "openai/toml"\n'
        '[[workspaces]]\nworkspace_id = "old"\nroot = "toml-project"\n',
        encoding="utf-8",
    )
    legacy = load_service_config(source)
    save_settings(
        legacy,
        DesktopSettings("openai/native", None, None, (WorkspaceConfig("native", native),)),
    )
    workbench = tmp_path / "workbench.json"
    workbench.write_text(json.dumps({"model": "openai/workbench", "api_base": ""}))

    from src.service.migration import migrate_configuration, preview_migration

    preview = preview_migration(source, workbench_path=workbench)
    assert preview.model == "openai/workbench"
    assert preview.model_source == "workbench"
    assert preview.workspaces == (WorkspaceConfig("native", native),)
    assert preview.workspace_source == "desktop"
    assert source.read_text().startswith('model = "openai/toml"')

    result = asyncio.run(migrate_configuration(source, workbench_path=workbench))
    assert result == preview
    config = load_service_config(source)
    assert config.schema_version == 1
    assert config.model == "openai/workbench"
    assert config.paths == legacy.paths
    assert (source.with_name("harness.toml.bak")).exists()

    async def grants():
        store = SQLiteControlStore(config.paths.control_db)
        await store.open()
        try:
            return await store.list_workspace_grants(config.profile_id)
        finally:
            await store.close()

    assert asyncio.run(grants()) == (WorkspaceConfig("native", native),)
    repeated = asyncio.run(migrate_configuration(source, workbench_path=workbench))
    assert repeated.model == preview.model
    assert repeated.workspaces == preview.workspaces
    assert repeated.model_source == "config"
