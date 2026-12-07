from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from pathlib import Path

DesktopLauncher = Callable[[str], Awaitable[None]]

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


def desktop_launcher(root: Path) -> DesktopLauncher:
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
