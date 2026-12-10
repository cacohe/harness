from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import ExitStack, asynccontextmanager, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from src.service.auth import KeyringTokenStore, LocalAuthenticator, TokenStore
from src.service.config import LocalServiceConfig
from src.service.instance_lock import SingleInstanceLock

if TYPE_CHECKING:
    import uvicorn


@contextmanager
def _service_locks(config: LocalServiceConfig) -> Iterator[None]:
    database_paths = (config.paths.run_db, config.paths.tool_db, config.paths.control_db)
    with ExitStack() as locks:
        for path in sorted(database_paths):
            path.parent.mkdir(parents=True, exist_ok=True)
            lock = path.with_suffix(path.suffix + ".service.lock")
            locks.enter_context(SingleInstanceLock(lock))
        yield


@asynccontextmanager
async def local_server(
    config: LocalServiceConfig,
    tokens: TokenStore,
    *,
    desktop: bool = False,
    native_control_secret: str | None = None,
) -> AsyncIterator[tuple[uvicorn.Server, LocalAuthenticator]]:
    import uvicorn

    from src.service.api import create_app
    from src.service.composition import create_local_service
    from src.service.model_settings import (
        CanonicalModelSettings,
        DesktopModelSettings,
        settings_file,
    )

    with _service_locks(config):
        token = tokens.load_or_create(config.profile_id)
        authenticator = LocalAuthenticator(token, port=config.port, profile_id=config.profile_id)
        settings = (
            CanonicalModelSettings(
                config.config_path, binding_db=config.paths.control_db, service_owner=True
            )
            if config.schema_version == 1 and config.config_path is not None
            else DesktopModelSettings(
                settings_file(config.profile_id), config.model, config.api_key, config.api_base
            )
            if desktop
            else None
        )
        service = await create_local_service(config, model_settings=settings)
        try:
            if isinstance(settings, CanonicalModelSettings):
                await asyncio.to_thread(settings.cleanup_retired_credentials)
            server = uvicorn.Server(
                uvicorn.Config(
                    create_app(
                        service,
                        authenticator,
                        max_request_bytes=config.max_request_bytes,
                        model_settings=settings,
                        max_list_items=config.max_list_items,
                        event_poll_seconds=config.event_poll_seconds,
                        desktop_ui_root=(
                            Path(__file__).resolve().parents[1] / "desktop" / "ui_dist"
                            if desktop
                            else None
                        ),
                        native_control_secret=native_control_secret,
                    ),
                    host=config.host,
                    port=config.port,
                    access_log=False,
                    log_config=(
                        None if getattr(sys, "frozen", False) else uvicorn.config.LOGGING_CONFIG
                    ),
                    proxy_headers=False,
                    timeout_graceful_shutdown=10,
                )
            )
            yield server, authenticator
        finally:
            await service.close()


async def serve_local(config: LocalServiceConfig) -> bool:
    async with local_server(config, KeyringTokenStore()) as (server, _):
        await server.serve()
        return server.started
