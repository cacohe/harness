from __future__ import annotations

import os
import stat
import unicodedata
from pathlib import Path, PurePosixPath

import pathspec

from src.service.config import WorkspaceConfig

_SENSITIVE_PARTS = frozenset({".git", ".ssh", ".gnupg", ".aws"})


class WorkspacePaths:
    def __init__(self, workspace: WorkspaceConfig) -> None:
        if type(workspace) is not WorkspaceConfig:
            raise ValueError("Workspace configuration is invalid")
        self.workspace_id = workspace.workspace_id
        self.root = workspace.root.resolve(strict=True)
        self._root_identity = _identity(self.root)
        self._ignore = _ignore_spec(self.root)

    def resolve(self, relative: str, *, for_write: bool = False) -> Path:
        parts = _relative_parts(relative)
        candidate = self.root.joinpath(*parts)
        _reject_sensitive(parts)
        self._check_components(candidate)
        if for_write:
            if not candidate.parent.is_dir():
                raise ValueError("Workspace write parent does not exist")
            resolved = candidate.resolve(strict=False)
        else:
            if not candidate.exists():
                raise ValueError("Workspace path does not exist")
            resolved = candidate.resolve(strict=True)
        self._check_containment(resolved)
        return resolved

    def display(self, path: Path) -> str:
        if not isinstance(path, Path):
            raise ValueError("Workspace path is invalid")
        self._check_containment(path)
        relative = _relative_to(path, self.root)
        current = self.root
        actual: list[str] = []
        for part in relative.parts:
            selected = part
            if current.is_dir():
                wanted = _text_identity(part)
                for child in current.iterdir():
                    if _text_identity(child.name) == wanted:
                        selected = child.name
                        break
            actual.append(selected)
            current /= selected
        return PurePosixPath(*actual).as_posix()

    def walk(
        self, relative: str = ".", *, max_files: int = 1_000, max_depth: int = 20
    ) -> tuple[Path, ...]:
        if type(max_files) is not int or not 1 <= max_files <= 100_000:
            raise ValueError("Workspace file limit is invalid")
        if type(max_depth) is not int or not 0 <= max_depth <= 100:
            raise ValueError("Workspace depth limit is invalid")
        base = self.resolve(relative)
        if not base.is_dir():
            raise ValueError("Workspace walk root is not a directory")
        base_depth = len(_relative_to(base, self.root).parts)
        found: list[Path] = []
        pending = [(base, 0)]
        while pending and len(found) < max_files:
            directory, depth = pending.pop()
            try:
                children = sorted(directory.iterdir(), key=lambda item: _text_identity(item.name))
            except OSError:
                raise ValueError("Workspace directory cannot be read") from None
            directories: list[Path] = []
            for child in children:
                self._check_components(child)
                relative_path = self.display(child)
                parts = PurePosixPath(relative_path).parts
                if _sensitive(parts) or self._ignored(relative_path, child.is_dir()):
                    continue
                metadata = child.lstat()
                if _is_link(metadata):
                    continue
                if stat.S_ISREG(metadata.st_mode):
                    found.append(child.resolve(strict=True))
                    if len(found) == max_files:
                        break
                elif stat.S_ISDIR(metadata.st_mode) and depth < max_depth:
                    if len(parts) - base_depth <= max_depth:
                        directories.append(child)
            pending.extend((item, depth + 1) for item in reversed(directories))
        return tuple(found)

    def is_visible(self, path: Path, *, directory: bool | None = None) -> bool:
        self._check_components(path)
        relative = self.display(path)
        parts = PurePosixPath(relative).parts
        if _sensitive(parts):
            return False
        if directory is None:
            directory = path.is_dir()
        return not self._ignored(relative, directory)

    def _ignored(self, relative: str, directory: bool) -> bool:
        return self._ignore.match_file(relative + ("/" if directory else ""))

    def _check_containment(self, path: Path) -> None:
        try:
            common = os.path.commonpath((self._root_identity, _identity(path)))
        except ValueError:
            raise ValueError("Workspace path escapes its root") from None
        if common != self._root_identity:
            raise ValueError("Workspace path escapes its root")

    def _check_components(self, candidate: Path) -> None:
        self._check_containment(candidate)
        relative = _relative_to(candidate, self.root)
        current = self.root
        for part in relative.parts:
            current /= part
            try:
                metadata = current.lstat()
            except FileNotFoundError:
                break
            if _is_link(metadata):
                raise ValueError("Workspace paths cannot traverse links")
        self._check_containment(candidate.resolve(strict=False))


def _relative_parts(value: str) -> tuple[str, ...]:
    if type(value) is not str or not value or "\0" in value or "\\" in value:
        raise ValueError("Workspace path must be relative")
    normalized = unicodedata.normalize("NFC", value)
    path = PurePosixPath(normalized)
    if (
        path.is_absolute()
        or path.parts
        and ":" in path.parts[0]
        or any(part == ".." for part in path.parts)
    ):
        raise ValueError("Workspace path must be relative")
    return tuple(part for part in path.parts if part not in {"", "."})


def _reject_sensitive(parts: tuple[str, ...]) -> None:
    if _sensitive(parts):
        raise ValueError("Workspace path is sensitive")


def _sensitive(parts: tuple[str, ...]) -> bool:
    lowered = tuple(part.casefold() for part in parts)
    return any(
        part in _SENSITIVE_PARTS
        or part == ".env"
        or part.startswith(".env.")
        and part != ".env.example"
        for part in lowered
    )


def _ignore_spec(root: Path) -> pathspec.PathSpec:
    lines: list[str] = []
    for name in (".gitignore", ".agentignore"):
        source = root / name
        if not source.is_file():
            continue
        try:
            lines.extend(source.read_text(encoding="utf-8").splitlines())
        except (OSError, UnicodeError):
            raise ValueError("Workspace ignore file cannot be read") from None
    return pathspec.GitIgnoreSpec.from_lines(lines)


def _relative_to(path: Path, root: Path) -> Path:
    try:
        return Path(os.path.relpath(path, root))
    except ValueError:
        raise ValueError("Workspace path escapes its root") from None


def _identity(path: Path) -> str:
    return os.path.normcase(unicodedata.normalize("NFC", os.path.abspath(path)))


def _text_identity(value: str) -> str:
    return os.path.normcase(unicodedata.normalize("NFC", value))


def _is_link(metadata: os.stat_result) -> bool:
    return bool(
        stat.S_ISLNK(metadata.st_mode)
        or getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )
