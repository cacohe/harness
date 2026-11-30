from __future__ import annotations

import asyncio
import os
import signal
import subprocess
from pathlib import Path

from src.adapters.tools.local import ToolReportedError
from src.adapters.tools.workspace_paths import WorkspacePaths

_ALLOWED_ENVIRONMENT = frozenset(
    {
        "GIT_TERMINAL_PROMPT",
        "LANG",
        "LC_ALL",
        "NO_COLOR",
        "PYTHONIOENCODING",
        "PYTHONUTF8",
        "TERM",
    }
)
_BASE_ENVIRONMENT = frozenset({"COMSPEC", "PATH", "PATHEXT", "SYSTEMROOT", "TEMP", "TMP", "WINDIR"})
_WINDOWS_NEW_PROCESS_GROUP = int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))


class RunCommandTool:
    def __init__(
        self,
        paths: WorkspacePaths,
        *,
        timeout_seconds: float = 60.0,
        max_output_bytes: int = 65_536,
        fixed_environment: dict[str, str] | None = None,
    ) -> None:
        if type(paths) is not WorkspacePaths:
            raise ValueError("Command workspace is invalid")
        if (
            isinstance(timeout_seconds, bool)
            or type(timeout_seconds) not in (int, float)
            or not 0.01 <= float(timeout_seconds) <= 3_600
        ):
            raise ValueError("Command timeout is invalid")
        if type(max_output_bytes) is not int or not 1 <= max_output_bytes <= 1_048_576:
            raise ValueError("Command output limit is invalid")
        self._paths = paths
        self._timeout = float(timeout_seconds)
        self._max_output = max_output_bytes
        self._fixed_environment = _fixed_environment(fixed_environment)

    async def __call__(self, arguments: dict[str, object]) -> dict[str, object]:
        if type(arguments) is not dict or set(arguments) - {
            "argv",
            "cwd",
            "env",
            "timeout_seconds",
        }:
            raise ValueError("Command arguments are invalid")
        argv = _argv(arguments.get("argv"))
        raw_cwd = arguments.get("cwd", ".")
        if type(raw_cwd) is not str:
            raise ValueError("Command cwd is invalid")
        cwd = self._paths.resolve(raw_cwd)
        if not cwd.is_dir():
            raise ValueError("Command cwd is invalid")
        environment = _environment(arguments.get("env", {}))
        environment.update(self._fixed_environment)
        raw_timeout = arguments.get("timeout_seconds", self._timeout)
        if (
            isinstance(raw_timeout, bool)
            or not isinstance(raw_timeout, (int, float))
            or not 0.01 <= float(raw_timeout) <= self._timeout
        ):
            raise ValueError("Command timeout is invalid")
        return await _execute_process(
            argv,
            cwd,
            environment,
            timeout=float(raw_timeout),
            max_output_bytes=self._max_output,
        )


def _argv(value: object) -> tuple[str, ...]:
    if (
        type(value) is not list
        or not 1 <= len(value) <= 256
        or any(
            type(item) is not str or not item or "\0" in item or len(item.encode("utf-8")) > 32_768
            for item in value
        )
    ):
        raise ValueError("Command argv is invalid")
    selected = tuple(value)
    if os.name == "nt" and Path(selected[0]).suffix.casefold() in {".bat", ".cmd"}:
        raise ValueError("Windows command scripts are not supported")
    return selected


def _environment(value: object) -> dict[str, str]:
    if type(value) is not dict or len(value) > len(_ALLOWED_ENVIRONMENT):
        raise ValueError("Command environment is invalid")
    selected = {
        name: content for name in _BASE_ENVIRONMENT if (content := os.environ.get(name)) is not None
    }
    for name, content in value.items():
        if (
            type(name) is not str
            or name not in _ALLOWED_ENVIRONMENT
            or type(content) is not str
            or "\0" in content
            or len(content.encode("utf-8")) > 4_096
        ):
            raise ValueError("Command environment is invalid")
        selected[name] = content
    return selected


def _fixed_environment(value: dict[str, str] | None) -> dict[str, str]:
    if value is None:
        return {}
    if type(value) is not dict or len(value) > 32:
        raise ValueError("Fixed command environment is invalid")
    selected: dict[str, str] = {}
    for name, content in value.items():
        if (
            type(name) is not str
            or not name
            or "=" in name
            or "\0" in name
            or type(content) is not str
            or "\0" in content
            or len(name.encode("utf-8")) > 256
            or len(content.encode("utf-8")) > 4_096
        ):
            raise ValueError("Fixed command environment is invalid")
        selected[name] = content
    return selected


async def _execute_process(
    argv: tuple[str, ...],
    cwd: Path,
    environment: dict[str, str],
    *,
    timeout: float,
    max_output_bytes: int,
) -> dict[str, object]:
    try:
        if os.name == "nt":
            process = await asyncio.create_subprocess_exec(
                *argv,
                cwd=cwd,
                env=environment,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                creationflags=_WINDOWS_NEW_PROCESS_GROUP,
            )
        else:
            process = await asyncio.create_subprocess_exec(
                *argv,
                cwd=cwd,
                env=environment,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
    except (OSError, ValueError):
        raise ToolReportedError('{"error":"command_start_failed"}') from None
    assert process.stdout is not None and process.stderr is not None
    stdout_task = asyncio.create_task(_drain(process.stdout, max_output_bytes))
    stderr_task = asyncio.create_task(_drain(process.stderr, max_output_bytes))
    wait_task = asyncio.create_task(process.wait())
    try:
        async with asyncio.timeout(timeout):
            exit_code, stdout_result, stderr_result = await asyncio.gather(
                wait_task, stdout_task, stderr_task
            )
    except TimeoutError:
        await _stop_and_drain(process, (wait_task, stdout_task, stderr_task))
        raise ToolReportedError('{"error":"command_timed_out"}') from None
    except asyncio.CancelledError:
        cleanup = asyncio.create_task(
            _stop_and_drain(process, (wait_task, stdout_task, stderr_task))
        )
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                continue
        await cleanup
        raise
    stdout, stdout_truncated = stdout_result
    stderr, stderr_truncated = stderr_result
    return {
        "exit_code": exit_code,
        "stdout": _decode(stdout, max_output_bytes),
        "stderr": _decode(stderr, max_output_bytes),
        "truncated": stdout_truncated or stderr_truncated,
    }


async def _drain(stream: asyncio.StreamReader, max_output_bytes: int) -> tuple[bytes, bool]:
    captured = bytearray()
    truncated = False
    while chunk := await stream.read(65_536):
        remaining = max_output_bytes - len(captured)
        if remaining > 0:
            captured.extend(chunk[:remaining])
        if len(chunk) > remaining:
            truncated = True
    return bytes(captured), truncated


def _decode(value: bytes, max_output_bytes: int) -> str:
    rendered = value.decode("utf-8", errors="replace").encode("utf-8")[:max_output_bytes]
    return rendered.decode("utf-8", errors="ignore")


async def _stop_and_drain(
    process: asyncio.subprocess.Process,
    tasks: tuple[asyncio.Task[object], ...],
) -> None:
    await _terminate_tree(process)
    await asyncio.gather(*tasks, return_exceptions=True)


async def _terminate_tree(process: asyncio.subprocess.Process) -> None:
    if os.name == "nt":
        try:
            killer = await asyncio.create_subprocess_exec(
                "taskkill",
                "/PID",
                str(process.pid),
                "/T",
                "/F",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await killer.wait()
        except OSError:
            process.kill()
    else:
        try:
            killpg = getattr(os, "killpg")
            sigkill = getattr(signal, "SIGKILL")
            killpg(process.pid, sigkill)
        except ProcessLookupError:
            pass
    try:
        await asyncio.wait_for(process.wait(), timeout=5)
    except TimeoutError:
        process.kill()
        await process.wait()
