from __future__ import annotations

import os
import stat
import unicodedata
from pathlib import Path, PurePosixPath

import pathspec

from src.service.config import WorkspaceConfig

_SENSITIVE_PARTS = frozenset(
    {
        ".git",
        ".ssh",
        ".gnupg",
        ".aws",
        ".azure",
        ".docker",
        ".kube",
        ".npmrc",
        ".pypirc",
        "credentials",
        "login data",
    }
)


class WorkspacePaths:
    def __init__(self, workspace: WorkspaceConfig, *, protected: tuple[Path, ...] = ()) -> None:
        if type(workspace) is not WorkspaceConfig:
            raise ValueError("Workspace configuration is invalid")
        self.workspace_id = workspace.workspace_id
        self.root = workspace.root.resolve(strict=True)
        if _sensitive(tuple(self.root.parts)):
            raise ValueError("Workspace root is sensitive")
        self._root_identity = _identity(self.root)
        self._protected = tuple(
            _identity(path.resolve(strict=False))
            for path in protected
            if _within(path.resolve(strict=False), self.root)
        )

    def resolve(self, relative: str, *, for_write: bool = False) -> Path:
        parts = _relative_parts(relative)
        canonical_parts = self._canonical_parts(parts)
        candidate = self.root.joinpath(*parts)
        _reject_sensitive(canonical_parts)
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
        self._check_visible(resolved, canonical_parts, for_write=for_write)
        return resolved

    def _canonical_parts(self, parts: tuple[str, ...]) -> tuple[str, ...]:
        current = self.root
        actual: list[str] = []
        for index, part in enumerate(parts):
            if part.rstrip(" .") != part:
                raise ValueError("Workspace path spelling is not canonical")
            if not current.is_dir():
                actual.extend(parts[index:])
                break
            selected = _select_entry(current, part)
            if selected is None:
                actual.extend(parts[index:])
                break
            actual.append(selected.name)
            current = selected
        return tuple(actual)

    def display(self, path: Path) -> str:
        if not isinstance(path, Path):
            raise ValueError("Workspace path is invalid")
        self._check_containment(path)
        relative = _relative_to(path, self.root)
        current = self.root
        actual: list[str] = []
        for part in relative.parts:
            selected = _select_entry(current, part) if current.is_dir() else None
            if selected is None:
                raise ValueError("Workspace path spelling is not canonical")
            actual.append(selected.name)
            current = selected
        return PurePosixPath(*actual).as_posix()

    def verify_open(self, path: Path, descriptor: int) -> None:
        if not isinstance(path, Path) or type(descriptor) is not int:
            raise ValueError("Workspace file handle is invalid")
        self._check_components(path)
        opened = os.fstat(descriptor)
        current = os.stat(path, follow_symlinks=False)
        if (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino):
            raise ValueError("Workspace path changed during open")
        self._check_containment(path.resolve(strict=True))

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
                metadata = child.lstat()
                if _is_link(metadata):
                    continue
                self._check_components(child)
                relative_path = self.display(child)
                parts = PurePosixPath(relative_path).parts
                if not self.is_visible(child, directory=stat.S_ISDIR(metadata.st_mode)):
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
        try:
            self._check_components(path)
            relative = self.display(path)
            parts = PurePosixPath(relative).parts
            self._check_visible(path, parts, for_write=False, directory=directory)
        except ValueError:
            return False
        return True

    def _ignored(self, relative: str, directory: bool) -> bool:
        parts = PurePosixPath(relative).parts
        ignored = False
        for depth in range(len(parts)):
            base = self.root.joinpath(*parts[:depth])
            local = PurePosixPath(*parts[depth:]).as_posix() + ("/" if directory else "")
            for name in (".gitignore", ".agentignore"):
                source = base / name
                if not source.is_file():
                    continue
                result = _ignore_file(source).check_file(local)
                if result.include is not None:
                    ignored = result.include
        return ignored

    def _check_containment(self, path: Path) -> None:
        try:
            common = os.path.commonpath((self._root_identity, _identity(path)))
        except ValueError:
            raise ValueError("Workspace path escapes its root") from None
        if common != self._root_identity:
            raise ValueError("Workspace path escapes its root")

    def _check_visible(
        self,
        path: Path,
        parts: tuple[str, ...],
        *,
        for_write: bool,
        directory: bool | None = None,
    ) -> None:
        identity = _identity(path)
        if any(
            identity == protected or os.path.commonpath((protected, identity)) == protected
            for protected in self._protected
        ):
            raise ValueError("Workspace path is protected")
        if _sensitive(parts):
            raise ValueError("Workspace path is sensitive")
        for index in range(1, len(parts) + 1):
            relative = PurePosixPath(*parts[:index]).as_posix()
            is_directory = index < len(parts) or (
                directory if directory is not None else path.is_dir() and not for_write
            )
            if self._ignored(relative, bool(is_directory)):
                raise ValueError("Workspace path is ignored")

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


def _ignore_file(source: Path) -> pathspec.GitIgnoreSpec:
    try:
        lines = source.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        raise ValueError("Workspace ignore file cannot be read") from None
    return pathspec.GitIgnoreSpec.from_lines(lines)


def _select_entry(directory: Path, spelling: str) -> Path | None:
    candidate = directory / spelling
    try:
        wanted_stat = candidate.stat(follow_symlinks=False)
    except FileNotFoundError:
        return None
    wanted = _text_identity(spelling)
    matches: list[Path] = []
    for child in directory.iterdir():
        if _text_identity(child.name) != wanted:
            continue
        try:
            if os.path.samestat(child.stat(follow_symlinks=False), wanted_stat):
                matches.append(child)
        except FileNotFoundError:
            continue
    if len(matches) != 1:
        raise ValueError("Workspace path spelling is not canonical")
    return matches[0]


def _relative_to(path: Path, root: Path) -> Path:
    try:
        return Path(os.path.relpath(path, root))
    except ValueError:
        raise ValueError("Workspace path escapes its root") from None


def _identity(path: Path) -> str:
    return os.path.normcase(unicodedata.normalize("NFC", os.path.abspath(path)))


def _within(path: Path, root: Path) -> bool:
    try:
        return os.path.commonpath((_identity(path), _identity(root))) == _identity(root)
    except ValueError:
        return False


def _text_identity(value: str) -> str:
    return os.path.normcase(unicodedata.normalize("NFC", value))


def _is_link(metadata: os.stat_result) -> bool:
    return bool(
        stat.S_ISLNK(metadata.st_mode)
        or getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )
