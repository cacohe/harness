"""Bounded, read-only Git inspection for an authorized project directory."""

from __future__ import annotations

import asyncio
import subprocess
import threading
from pathlib import Path, PurePosixPath
from typing import TypedDict

_MAX_STATUS_BYTES = 262_144
_MAX_DIFF_BYTES = 262_144
_MAX_FILES = 256


class _ChangedFile(TypedDict):
    path: str
    status: str
    staged: bool
    untracked: bool


class _ProjectStatus(TypedDict):
    files: list[_ChangedFile]
    truncated: bool


def _git(root: Path, limit: int, *args: str) -> tuple[bytes, bool]:
    process = subprocess.Popen(
        ["git", "-C", str(root), "-c", "core.fsmonitor=false", "--no-pager", *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    timer = threading.Timer(5, process.kill)
    timer.start()
    try:
        assert process.stdout is not None
        output = process.stdout.read(limit + 1)
        truncated = len(output) > limit
        if truncated:
            process.kill()
        process.wait(timeout=1)
        if process.returncode != 0 and not truncated:
            raise ValueError("Project Git data is unavailable")
        return output[:limit], truncated
    except (subprocess.TimeoutExpired, OSError) as error:
        process.kill()
        raise ValueError("Project Git data is unavailable") from error
    finally:
        timer.cancel()
        if process.stdout is not None:
            process.stdout.close()


def _validate_root(root: Path) -> Path:
    if not root.is_dir() or root.is_symlink():
        raise ValueError("Project is unavailable")
    resolved = root.resolve(strict=True)
    data, truncated = _git(resolved, 4096, "rev-parse", "--show-toplevel")
    if truncated or Path(data.decode("utf-8", "strict").strip()).resolve() != resolved:
        raise ValueError("Project is not a Git root")
    return resolved


def _path(root: Path, name: str) -> Path:
    if type(name) is not str or len(name.encode("utf-8")) > 4096:
        raise ValueError("Invalid project path")
    pure = PurePosixPath(name)
    if name in ("", ".") or pure.is_absolute() or ".." in pure.parts or "\\" in name:
        raise ValueError("Invalid project path")
    candidate = root.joinpath(*pure.parts)
    current = root
    for part in pure.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("Project path is a symlink")
    if not candidate.resolve(strict=False).is_relative_to(root):
        raise ValueError("Project path escapes its root")
    return candidate


def _status(root: Path) -> _ProjectStatus:
    root = _validate_root(root)
    raw, truncated = _git(
        root, _MAX_STATUS_BYTES, "status", "--porcelain=v1", "--untracked-files=normal", "-z"
    )
    chunks = raw.split(b"\0")
    files: list[_ChangedFile] = []
    index = 0
    while index < len(chunks) - 1 and len(files) < _MAX_FILES:
        entry = chunks[index]
        index += 1
        if len(entry) < 4 or entry[2:3] != b" ":
            truncated = True
            break
        xy = entry[:2].decode("ascii", "replace")
        try:
            name = entry[3:].decode("utf-8", "strict")
            _path(root, name)
        except (UnicodeError, ValueError):
            continue
        files.append(
            {"path": name, "status": xy, "staged": xy[0] not in (" ", "?"), "untracked": xy == "??"}
        )
        if "R" in xy or "C" in xy:
            index += 1
    if index < len(chunks) - 1 or len(files) >= _MAX_FILES:
        truncated = True
    return {"files": files, "truncated": truncated}


async def project_changes(root: Path) -> dict[str, object]:
    return dict(await asyncio.to_thread(_status, root))


def _diff(root: Path, name: str) -> dict[str, object]:
    status = _status(root)
    file = next((item for item in status["files"] if item["path"] == name), None)
    if file is None:
        raise ValueError("Project path is not changed")
    root = root.resolve(strict=True)
    _path(root, name)
    if file["untracked"]:
        return {"path": name, "diff": "", "truncated": False}
    remaining = _MAX_DIFF_BYTES
    pieces: list[bytes] = []
    truncated = False
    for staged in (False, True):
        args = [
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "--no-renames",
            "--unified=3",
        ]
        if staged:
            args.append("--cached")
        args.extend(["--", name])
        data, cut = _git(root, remaining, *args)
        if b"Binary files " in data or b"GIT binary patch" in data:
            return {"path": name, "diff": "", "truncated": False}
        pieces.append(data)
        remaining -= len(data)
        truncated |= cut
        if remaining == 0:
            truncated = True
            break
    return {
        "path": name,
        "diff": b"\n".join(pieces).decode("utf-8", "replace"),
        "truncated": truncated,
    }


async def project_diff(root: Path, name: str) -> dict[str, object]:
    return await asyncio.to_thread(_diff, root, name)
