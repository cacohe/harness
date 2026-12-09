"""Entry point for the frozen Windows desktop backend."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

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


def _release_smoke_test() -> None:
    from src.core.context.model import ModelMessage, ModelRequest, ModelRole
    from src.service.model_settings import CanonicalModelSettings

    resolved, _ = CanonicalModelSettings(default_config_path()).active_preferences()
    endpoint = resolved.endpoint
    url = urlsplit(endpoint.api_base)
    if (
        endpoint.provider != "deepseek"
        or url.scheme != "http"
        or url.hostname not in {"localhost", "127.0.0.1", "::1"}
        or not resolved.key
    ):
        raise ValueError("Release smoke configuration is invalid.")
    try:
        response = asyncio.run(
            resolved.gateway(32).complete(
                ModelRequest((ModelMessage(ModelRole.USER, "Reply OK."),))
            )
        )
    except Exception as error:
        raise RuntimeError(f"Release smoke request failed: {type(error).__name__}") from None
    if response.text != "OK.":
        raise RuntimeError("Release smoke provider returned an unexpected response.")


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    try:
        if args == ["--self-test"]:
            _self_test()
            return 0
        if args == ["--release-smoke-test"]:
            _release_smoke_test()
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
        if args in (["--self-test"], ["--release-smoke-test"]):
            report = os.environ.get("HARNESS_SELFTEST_REPORT")
            if report:
                try:
                    message = (
                        f"{type(error).__name__}: release smoke failed"
                        if args == ["--release-smoke-test"]
                        else f"{type(error).__name__}: {error}"
                    )
                    Path(report).write_text(message, encoding="utf-8")
                except OSError:
                    pass
            return 1
        show_startup_error("Harness could not start. Check the installation and local settings.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
