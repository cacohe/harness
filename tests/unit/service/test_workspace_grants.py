from __future__ import annotations

import asyncio

import pytest
from src.service.config import WorkspaceConfig
from src.service.control_store import SQLiteControlStore


def test_workspace_grants_are_durable_and_profile_scoped(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    path = tmp_path / "control.db"

    async def scenario():
        first = SQLiteControlStore(path)
        await first.open()
        await first.replace_workspace_grants("personal", (WorkspaceConfig("project", root),))
        await first.close()
        second = SQLiteControlStore(path)
        await second.open()
        try:
            assert await second.list_workspace_grants("personal") == (
                WorkspaceConfig("project", root),
            )
            assert await second.list_workspace_grants("other") == ()
            await second.replace_workspace_grants("personal", ())
            assert await second.list_workspace_grants("personal") == ()
        finally:
            await second.close()

    asyncio.run(scenario())


def test_workspace_grant_refuses_folder_that_disappeared_before_save(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    grant = WorkspaceConfig("project", root)
    root.rmdir()

    async def scenario():
        store = SQLiteControlStore(tmp_path / "control.db")
        await store.open()
        try:
            with pytest.raises(ValueError):
                await store.replace_workspace_grants("personal", (grant,))
            assert await store.list_workspace_grants("personal") == ()
        finally:
            await store.close()

    asyncio.run(scenario())


def test_structured_service_loads_workspace_grants_from_control_database(tmp_path):
    from src.service.composition import create_local_service
    from src.service.config import load_service_config

    source = tmp_path / "config.toml"
    source.write_text('schema_version = 1\ndata_root = "data"\n[model]\nname = "test/model"\n')
    root = tmp_path / "project"
    root.mkdir()
    config = load_service_config(source)

    async def scenario():
        store = SQLiteControlStore(config.paths.control_db)
        config.paths.control_db.parent.mkdir()
        await store.open()
        await store.replace_workspace_grants("default", (WorkspaceConfig("project", root),))
        await store.close()
        service = await create_local_service(config)
        try:
            assert service.workspaces == (WorkspaceConfig("project", root),)
        finally:
            await service.close()

    asyncio.run(scenario())
