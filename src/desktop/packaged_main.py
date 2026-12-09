"""Entry point for the frozen Windows desktop backend."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from src.desktop.launcher import installed_electron_executable
from src.service.config import default_config_path


def run_cli(args: list[str]) -> int:
    from src.cli.main import app

    result = app(args=args, prog_name="Harness", standalone_mode=False)
    return result if isinstance(result, int) else 0


def show_startup_error(message: str) -> None:
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, "Harness", 0x10)
    else:
        print(message, file=sys.stderr)


def desktop_ui_root() -> Path:
    from src.desktop import ui

    return Path(ui.__file__).resolve().parent / "ui_dist"


def _self_test() -> None:
    import tkinter  # noqa: F401

    import litellm  # noqa: F401
    import tiktoken
    import uvicorn
    from fastapi import FastAPI

    if sys.platform == "win32":
        import keyring.backends.Windows  # noqa: F401

    from src.desktop.ui import _manifest, _safe_file

    root = desktop_ui_root()
    _safe_file(root, "index.html")
    _manifest(root)
    tiktoken.get_encoding("cl100k_base")
    uvicorn.Config(FastAPI(), log_config=None).load()
    if getattr(sys, "frozen", False):
        installed_electron_executable(Path(sys.executable))


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    try:
        if args == ["--self-test"]:
            _self_test()
            return 0
        if args:
            raise ValueError("Unsupported desktop launch argument")
        from src.service.configuration import create_default_configuration

        config = default_config_path()
        if not config.exists():
            create_default_configuration(config)
        if run_cli(["--config", str(config), "desktop"]) != 0:
            raise RuntimeError("Desktop command failed")
        return 0
    except Exception as error:
        if args == ["--self-test"]:
            report = os.environ.get("HARNESS_SELFTEST_REPORT")
            if report:
                try:
                    Path(report).write_text(f"{type(error).__name__}: {error}", encoding="utf-8")
                except OSError:
                    pass
            return 1
        show_startup_error("Harness could not start. Check the installation and local settings.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
