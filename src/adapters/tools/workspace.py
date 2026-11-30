from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import stat
import tempfile
import threading
from pathlib import Path, PurePosixPath

from src.adapters.tools.catalog import ToolCatalogEntry
from src.adapters.tools.command import RunCommandTool
from src.adapters.tools.workspace_paths import WorkspacePaths
from src.core.tools.contracts import ToolSpec

_MAX_FILE_BYTES = 16 * 1_048_576
_MAX_PATCH_BYTES = 262_144
_MAX_PATCHED_BYTES = 16 * 1_048_576
_HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: .*)?\n?$")


def workspace_entries(workspaces: tuple[WorkspacePaths, ...]) -> tuple[ToolCatalogEntry, ...]:
    if type(workspaces) is not tuple or any(
        type(item) is not WorkspacePaths for item in workspaces
    ):
        raise ValueError("Workspace tools require a tuple of workspaces")
    entries: list[ToolCatalogEntry] = []
    multiple = len(workspaces) > 1
    for paths in workspaces:
        prefix = f"{paths.workspace_id}__" if multiple else ""
        command = RunCommandTool(paths)
        definitions = (
            (
                "file_read",
                "Read one bounded UTF-8 file from the selected workspace.",
                _schema(
                    {"path": {"type": "string"}, "max_bytes": {"type": "integer"}},
                    ("path",),
                ),
                FileReadTool(paths),
                False,
                False,
                "file-read",
            ),
            (
                "directory_list",
                "List one bounded directory in deterministic order.",
                _schema(
                    {"path": {"type": "string"}, "limit": {"type": "integer"}},
                    ("path",),
                ),
                DirectoryListTool(paths),
                False,
                False,
                "directory-list",
            ),
            (
                "workspace_search",
                "Search bounded UTF-8 workspace files while honoring ignore rules.",
                _schema(
                    {
                        "path": {"type": "string"},
                        "query": {"type": "string"},
                        "max_results": {"type": "integer"},
                    },
                    ("query",),
                ),
                WorkspaceSearchTool(paths),
                False,
                False,
                "workspace-search",
            ),
            (
                "apply_patch",
                "Apply one unified diff with an optimistic preimage hash.",
                _schema(
                    {
                        "path": {"type": "string"},
                        "sha256_before": {"type": "string"},
                        "patch": {"type": "string"},
                    },
                    ("path", "sha256_before", "patch"),
                ),
                ApplyPatchTool(paths),
                True,
                True,
                "apply-patch",
            ),
            (
                "git_status",
                "Read bounded Git porcelain status for the selected workspace.",
                _schema({"limit": {"type": "integer"}}, ()),
                GitStatusTool(paths),
                False,
                False,
                "git-status",
            ),
            (
                "run_command",
                "Run one bounded native argv command without a shell.",
                _schema(
                    {
                        "argv": {"type": "array", "items": {"type": "string"}},
                        "cwd": {"type": "string"},
                        "env": {"type": "object"},
                        "timeout_seconds": {"type": "number"},
                    },
                    ("argv",),
                ),
                command,
                True,
                True,
                "command",
            ),
        )
        for name, description, schema, handler, mutating, approval, scope in definitions:
            spec = ToolSpec(
                prefix + name,
                description,
                schema,
                requires_approval=approval,
                approval_scope=scope,
                workspace_id=paths.workspace_id,
            )
            bound_handler = handler.__call__ if mutating else handler
            entries.append(ToolCatalogEntry(spec, bound_handler, mutating))
    return tuple(entries)


class FileReadTool:
    def __init__(self, paths: WorkspacePaths) -> None:
        self._paths = paths

    async def __call__(self, arguments: dict[str, object]) -> dict[str, object]:
        _keys(arguments, required={"path"}, optional={"max_bytes"})
        path = _path_argument(arguments["path"])
        limit = arguments.get("max_bytes", 65_536)
        if type(limit) is not int or not 1 <= limit <= 1_048_576:
            raise ValueError("File read limit is invalid")
        selected = self._paths.resolve(path)
        if not selected.is_file():
            raise ValueError("File read target is invalid")
        content, size, digest = await asyncio.to_thread(_read_file, self._paths, selected, limit)
        if b"\0" in content:
            raise ValueError("File is binary")
        try:
            text = _decode_file_prefix(content, truncated=size > len(content))
        except UnicodeDecodeError:
            raise ValueError("File is not UTF-8 text") from None
        return {
            "path": self._paths.display(selected),
            "content": text,
            "returned_bytes": len(content),
            "truncated": size > len(content),
            "sha256": digest,
        }


class DirectoryListTool:
    def __init__(self, paths: WorkspacePaths) -> None:
        self._paths = paths

    async def __call__(self, arguments: dict[str, object]) -> dict[str, object]:
        _keys(arguments, required={"path"}, optional={"limit"})
        relative = _path_argument(arguments["path"])
        limit = arguments.get("limit", 128)
        if type(limit) is not int or not 1 <= limit <= 1_024:
            raise ValueError("Directory list limit is invalid")
        selected = self._paths.resolve(relative)
        return await asyncio.to_thread(self._list, selected, limit)

    def _list(self, selected: Path, limit: int) -> dict[str, object]:
        if not selected.is_dir():
            raise ValueError("Directory list target is invalid")
        visible = []
        scanned = 0
        for child in selected.iterdir():
            scanned += 1
            if scanned > 10_000:
                raise ValueError("Directory contains too many entries")
            metadata = child.lstat()
            if stat.S_ISLNK(metadata.st_mode) or not self._paths.is_visible(
                child, directory=stat.S_ISDIR(metadata.st_mode)
            ):
                continue
            if stat.S_ISDIR(metadata.st_mode):
                kind = "directory"
                size = None
            elif stat.S_ISREG(metadata.st_mode):
                kind = "file"
                size = metadata.st_size
            else:
                continue
            visible.append({"path": self._paths.display(child), "type": kind, "size_bytes": size})
        visible.sort(key=lambda item: str(item["path"]).casefold())
        return {"entries": visible[:limit], "truncated": len(visible) > limit}


class WorkspaceSearchTool:
    def __init__(self, paths: WorkspacePaths) -> None:
        self._paths = paths

    async def __call__(self, arguments: dict[str, object]) -> dict[str, object]:
        _keys(arguments, required={"query"}, optional={"path", "max_results"})
        query = arguments["query"]
        relative = arguments.get("path", ".")
        limit = arguments.get("max_results", 128)
        if (
            type(query) is not str
            or not query
            or "\0" in query
            or len(query.encode("utf-8")) > 1_024
            or type(relative) is not str
            or type(limit) is not int
            or not 1 <= limit <= 1_024
        ):
            raise ValueError("Workspace search arguments are invalid")
        return await asyncio.to_thread(self._search, relative, query, limit)

    def _search(self, relative: str, query: str, limit: int) -> dict[str, object]:
        matches: list[dict[str, object]] = []
        for path in self._paths.walk(relative, max_files=10_000, max_depth=100):
            if path.stat().st_size > 1_048_576:
                continue
            try:
                content = _read_file(self._paths, path, 1_048_576)[0].decode(
                    "utf-8", errors="strict"
                )
            except (OSError, UnicodeError):
                continue
            for number, line in enumerate(content.splitlines(), start=1):
                if query in line:
                    matches.append(
                        {
                            "path": self._paths.display(path),
                            "line": number,
                            "text": line[:512],
                        }
                    )
                    if len(matches) == limit:
                        return {"matches": matches, "truncated": True}
        return {"matches": matches, "truncated": False}


class ApplyPatchTool:
    def __init__(self, paths: WorkspacePaths) -> None:
        self._paths = paths
        self._lock = threading.Lock()

    async def __call__(self, arguments: dict[str, object]) -> dict[str, object]:
        _keys(arguments, required={"path", "sha256_before", "patch"}, optional=set())
        path = _path_argument(arguments["path"])
        before = arguments["sha256_before"]
        patch = arguments["patch"]
        if (
            type(before) is not str
            or before != "missing"
            and not re.fullmatch(r"[0-9a-f]{64}", before)
            or type(patch) is not str
            or not patch
            or len(patch.encode("utf-8")) > _MAX_PATCH_BYTES
        ):
            raise ValueError("Patch arguments are invalid")
        cancelled = threading.Event()
        task = asyncio.create_task(asyncio.to_thread(self._apply, path, before, patch, cancelled))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled.set()
            try:
                await asyncio.shield(task)
            except Exception:
                pass
            raise

    def _apply(
        self, relative: str, before: str, patch: str, cancelled: threading.Event
    ) -> dict[str, object]:
        with self._lock:
            return self._apply_serialized(relative, before, patch, cancelled)

    def _apply_serialized(
        self, relative: str, before: str, patch: str, cancelled: threading.Event
    ) -> dict[str, object]:
        target = self._paths.resolve(relative, for_write=True)
        existed = target.exists()
        if existed:
            original, size, _ = _read_file(self._paths, target, _MAX_PATCHED_BYTES)
            if size > _MAX_PATCHED_BYTES:
                raise ValueError("Patch target is invalid")
            if b"\0" in original:
                raise ValueError("Patch target is invalid")
        else:
            original = b""
        actual = hashlib.sha256(original).hexdigest() if existed else "missing"
        if actual != before:
            raise ValueError("Patch target changed")
        try:
            original_text = original.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            raise ValueError("Patch target is not UTF-8") from None
        newline = "\r\n" if "\r\n" in original_text else "\n"
        normalized = original_text.replace("\r\n", "\n")
        updated = _apply_unified_diff(normalized, patch, relative, create=not existed)
        if existed and newline == "\r\n":
            updated = updated.replace("\n", "\r\n")
        payload = updated.encode("utf-8")
        if len(payload) > _MAX_PATCHED_BYTES:
            raise ValueError("Patched file is too large")
        descriptor, temporary = tempfile.mkstemp(prefix=".harness-patch-", dir=target.parent)
        staged = Path(temporary)
        try:
            with os.fdopen(descriptor, "wb") as output:
                self._paths.verify_open(staged, output.fileno())
                output.write(payload)
                output.flush()
                os.fsync(output.fileno())
            if cancelled.is_set():
                raise asyncio.CancelledError
            verified = self._paths.resolve(relative, for_write=True)
            if verified != target:
                raise ValueError("Patch target changed")
            current_exists = target.exists()
            if current_exists:
                current, current_size, _ = _read_file(self._paths, target, _MAX_PATCHED_BYTES)
                if current_size > _MAX_PATCHED_BYTES:
                    raise ValueError("Patch target changed")
            else:
                current = b""
            current_digest = hashlib.sha256(current).hexdigest() if current_exists else "missing"
            if current_digest != before:
                raise ValueError("Patch target changed")
            if cancelled.is_set():
                raise asyncio.CancelledError
            if existed:
                os.chmod(staged, stat.S_IMODE(target.stat().st_mode))
            os.replace(staged, target)
        finally:
            try:
                staged.unlink()
            except FileNotFoundError:
                pass
        return {
            "path": self._paths.display(target),
            "sha256_before": before,
            "sha256_after": hashlib.sha256(payload).hexdigest(),
            "size_bytes": len(payload),
        }


class GitStatusTool:
    def __init__(self, paths: WorkspacePaths) -> None:
        self._paths = paths
        self._command = RunCommandTool(
            paths,
            timeout_seconds=15,
            max_output_bytes=1_048_576,
            fixed_environment={
                "GIT_ATTR_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_TERMINAL_PROMPT": "0",
            },
        )

    async def __call__(self, arguments: dict[str, object]) -> dict[str, object]:
        _keys(arguments, required=set(), optional={"limit"})
        limit = arguments.get("limit", 128)
        if type(limit) is not int or not 1 <= limit <= 1_024:
            raise ValueError("Git status limit is invalid")
        marker = self._paths.root / ".git"
        if not marker.is_dir() or marker.is_symlink():
            raise ValueError("Workspace is not a Git repository root")
        object_format = await self._git("rev-parse", "--show-object-format")
        algorithm = str(object_format["stdout"]).strip()
        if object_format["exit_code"] != 0 or algorithm not in {"sha1", "sha256"}:
            raise ValueError("Git status failed")
        index_result = await self._git("ls-files", "--stage", "-z", "--")
        if index_result["exit_code"] != 0:
            raise ValueError("Git status failed")
        index = _parse_git_index(str(index_result["stdout"]))
        head_check = await self._git("rev-parse", "--verify", "HEAD")
        if head_check["exit_code"] == 0:
            tree_result = await self._git("ls-tree", "-r", "-z", "HEAD", "--")
            if tree_result["exit_code"] != 0:
                raise ValueError("Git status failed")
            head = _parse_git_tree(str(tree_result["stdout"]))
        elif head_check["exit_code"] in {1, 128}:
            head = {}
        else:
            raise ValueError("Git status failed")

        records: list[dict[str, object]] = []
        tracked = set(index) | set(head)
        for path in sorted(tracked, key=str.casefold):
            try:
                selected = self._paths.resolve(path, for_write=True)
            except ValueError:
                continue
            index_entry = index.get(path)
            head_entry = head.get(path)
            if index_entry is None:
                staged = "D"
                worktree = " "
            elif index_entry[2] != "0":
                staged = "U"
                worktree = " "
            else:
                staged = (
                    "A"
                    if head_entry is None
                    else "M"
                    if index_entry[:2] != head_entry
                    else " "
                )
                if not selected.exists():
                    worktree = "D"
                elif not selected.is_file():
                    worktree = "M"
                else:
                    worktree = (
                        " "
                        if _git_blob_digest(self._paths, selected, algorithm) == index_entry[1]
                        else "M"
                    )
            if staged != " " or worktree != " ":
                records.append({"status": staged + worktree, "path": path})

        for selected in self._paths.walk(max_files=10_000, max_depth=100):
            path = self._paths.display(selected)
            if path not in index:
                records.append({"status": "??", "path": path})
        records.sort(key=lambda item: str(item["path"]).casefold())
        return {"entries": records[:limit], "truncated": len(records) > limit}

    async def _git(self, *arguments: str) -> dict[str, object]:
        result = await self._command(
            {
                "argv": [
                    "git",
                    "--no-pager",
                    "-c",
                    "alias.status=",
                    "-c",
                    "core.quotepath=false",
                    "-c",
                    "core.fsmonitor=false",
                    "-c",
                    f"core.hooksPath={os.devnull}",
                    "-c",
                    "credential.helper=",
                    "-c",
                    "diff.external=",
                    "-c",
                    "submodule.recurse=false",
                    "--no-optional-locks",
                    *arguments,
                ]
            }
        )
        if result["truncated"]:
            raise ValueError("Git status failed")
        return result


def _parse_git_index(output: str) -> dict[str, tuple[str, str, str]]:
    entries: dict[str, tuple[str, str, str]] = {}
    for record in output.split("\0"):
        if not record:
            continue
        try:
            metadata, raw_path = record.split("\t", 1)
            mode, oid, stage = metadata.split(" ")
        except ValueError:
            raise ValueError("Git index output is invalid") from None
        path = PurePosixPath(raw_path).as_posix()
        if path in entries or stage not in {"0", "1", "2", "3"}:
            raise ValueError("Git index output is invalid")
        entries[path] = (mode, oid, stage)
    return entries


def _parse_git_tree(output: str) -> dict[str, tuple[str, str]]:
    entries: dict[str, tuple[str, str]] = {}
    for record in output.split("\0"):
        if not record:
            continue
        try:
            metadata, raw_path = record.split("\t", 1)
            mode, kind, oid = metadata.split(" ")
        except ValueError:
            raise ValueError("Git tree output is invalid") from None
        if kind != "blob":
            continue
        path = PurePosixPath(raw_path).as_posix()
        if path in entries:
            raise ValueError("Git tree output is invalid")
        entries[path] = (mode, oid)
    return entries


def _git_blob_digest(paths: WorkspacePaths, path: Path, algorithm: str) -> str:
    digest = hashlib.new(algorithm)
    with path.open("rb") as source:
        paths.verify_open(path, source.fileno())
        size = os.fstat(source.fileno()).st_size
        digest.update(f"blob {size}\0".encode())
        while chunk := source.read(65_536):
            digest.update(chunk)
    return digest.hexdigest()


def _schema(properties: dict[str, object], required: tuple[str, ...]) -> str:
    return json.dumps(
        {
            "type": "object",
            "properties": properties,
            "required": list(required),
            "additionalProperties": False,
        },
        separators=(",", ":"),
        sort_keys=True,
    )


def _keys(arguments: dict[str, object], *, required: set[str], optional: set[str]) -> None:
    if (
        type(arguments) is not dict
        or not required <= set(arguments)
        or set(arguments) - required - optional
    ):
        raise ValueError("Tool arguments are invalid")


def _path_argument(value: object) -> str:
    if type(value) is not str or not value or "\0" in value:
        raise ValueError("Tool path is invalid")
    return value


def _read_file(paths: WorkspacePaths, path: Path, limit: int) -> tuple[bytes, int, str]:
    size = path.stat().st_size
    if not 0 <= size <= _MAX_FILE_BYTES:
        raise ValueError("File is too large")
    digest = hashlib.sha256()
    content = bytearray()
    with path.open("rb") as source:
        paths.verify_open(path, source.fileno())
        while chunk := source.read(65_536):
            digest.update(chunk)
            if len(content) < limit:
                content.extend(chunk[: limit - len(content)])
    return bytes(content), size, digest.hexdigest()


def _decode_file_prefix(value: bytes, *, truncated: bool) -> str:
    try:
        return value.decode("utf-8", errors="strict")
    except UnicodeDecodeError as error:
        if truncated and error.reason == "unexpected end of data":
            return value[: error.start].decode("utf-8", errors="strict")
        raise


def _apply_unified_diff(original: str, patch: str, relative: str, *, create: bool) -> str:
    lines = patch.splitlines(keepends=True)
    if len(lines) < 3 or not lines[0].startswith("--- ") or not lines[1].startswith("+++ "):
        raise ValueError("Patch header is invalid")
    old_name = lines[0][4:].strip()
    new_name = lines[1][4:].strip()
    expected_old = "/dev/null" if create else f"a/{relative}"
    if old_name != expected_old or new_name != f"b/{relative}":
        raise ValueError("Patch header does not match target")
    if any(line.startswith(("--- ", "+++ ")) for line in lines[2:]):
        raise ValueError("Patch must contain exactly one file")
    source = original.splitlines(keepends=True)
    result: list[str] = []
    cursor = 0
    index = 2
    saw_hunk = False
    while index < len(lines):
        match = _HUNK.fullmatch(lines[index])
        if match is None:
            raise ValueError("Patch hunk is invalid")
        saw_hunk = True
        old_start = int(match.group(1))
        old_count = int(match.group(2) or 1)
        new_count = int(match.group(4) or 1)
        position = old_start if old_count == 0 else old_start - 1
        if position < cursor or position > len(source):
            raise ValueError("Patch hunk is out of range")
        result.extend(source[cursor:position])
        consumed = produced = 0
        index += 1
        while index < len(lines) and not lines[index].startswith("@@ "):
            line = lines[index]
            if not line or line[0] not in {" ", "+", "-"}:
                raise ValueError("Patch line is invalid")
            payload = line[1:]
            if line[0] in {" ", "-"}:
                if position >= len(source) or source[position] != payload:
                    raise ValueError("Patch context does not match")
                position += 1
                consumed += 1
            if line[0] in {" ", "+"}:
                result.append(payload)
                produced += 1
            index += 1
        if consumed != old_count or produced != new_count:
            raise ValueError("Patch hunk counts do not match")
        cursor = position
    if not saw_hunk:
        raise ValueError("Patch has no hunks")
    result.extend(source[cursor:])
    return "".join(result)
