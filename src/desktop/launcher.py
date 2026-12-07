from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path

from src.service.auth import MemoryTokenStore
from src.service.config import LocalServiceConfig
from src.service.server import local_server

DesktopLauncher = Callable[[str], Awaitable[None]]


class DesktopSettingsRequested(Exception):
    """The user confirmed opening settings in the native window."""


class _ReconnectRequested(Exception):
    """The user confirmed replacing the desktop session."""


# The window needs desktop session variables. Model provider credentials stay in Python.
_WINDOW_ENV = frozenset(
    {
        "APPDATA",
        "DBUS_SESSION_BUS_ADDRESS",
        "DISPLAY",
        "HOME",
        "LANG",
        "LC_ALL",
        "LOCALAPPDATA",
        "PATH",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "TMPDIR",
        "USERPROFILE",
        "WAYLAND_DISPLAY",
        "XAUTHORITY",
        "XDG_CACHE_HOME",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_RUNTIME_DIR",
        "XDG_SESSION_TYPE",
    }
)


def desktop_launcher(root: Path = Path(__file__).resolve().parents[2]) -> DesktopLauncher:
    package = root / "desktop"
    electron = package / "node_modules" / "electron"
    try:
        distribution = (electron / "dist").resolve()
        binary = (distribution / (electron / "path.txt").read_text().strip()).resolve()
        if not binary.is_relative_to(distribution) or not binary.is_file():
            raise ValueError("Invalid Electron executable")
    except (OSError, ValueError):
        raise RuntimeError("Install the desktop shell before launching") from None

    async def launch(url: str) -> None:
        environment = {
            name: value for name, value in os.environ.items() if name.upper() in _WINDOW_ENV
        }
        process = await asyncio.create_subprocess_exec(
            binary,
            package.resolve(),
            env=environment,
            stdin=asyncio.subprocess.PIPE,
        )
        try:
            await process.communicate(url.encode("ascii"))
            # Only the Electron main process handles these native dialog actions.
            if process.returncode == 42:
                raise DesktopSettingsRequested
            if process.returncode == 43:
                raise _ReconnectRequested
            if process.returncode:
                raise RuntimeError("The desktop window exited unsuccessfully")
        finally:
            if process.returncode is None:
                try:
                    process.terminate()
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(process.wait(), timeout=5)
                except TimeoutError:
                    process.kill()
                    await process.wait()

    return launch


async def run_desktop(config: LocalServiceConfig, launch: DesktopLauncher) -> bool:
    async with local_server(config, MemoryTokenStore(), desktop=True) as (server, authenticator):

        async def open_window() -> None:
            try:
                while not server.started:
                    await asyncio.sleep(0.05)
                sessions = authenticator.browser_sessions
                while True:
                    grant = sessions.issue_bootstrap()
                    try:
                        await launch(f"{authenticator.browser_origin}/?desktop=1#bootstrap={grant}")
                        break
                    except _ReconnectRequested:
                        sessions.revoke_all()
            finally:
                server.should_exit = True

        window = asyncio.create_task(open_window())
        try:
            await server.serve()
            if window.done():
                await window
            return server.started
        finally:
            if not window.done():
                window.cancel()
                with suppress(asyncio.CancelledError):
                    await window
