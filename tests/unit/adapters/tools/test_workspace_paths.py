import ctypes
import os
from pathlib import Path

import pytest
from src.adapters.tools.workspace_paths import WorkspacePaths
from src.service.config import WorkspaceConfig


def workspace(tmp_path):
    return WorkspacePaths(WorkspaceConfig("project", tmp_path.resolve()))


@pytest.mark.parametrize(
    "value",
    [
        "../outside.txt",
        "nested/../../outside.txt",
        "C:/Windows/System32/config",
        "/absolute/path",
        "nested\\windows.txt",
        ".git/config",
        ".env",
        ".env.local",
        ".ssh/id_rsa",
        ".aws/credentials",
    ],
)
def test_resolve_rejects_escape_absolute_sensitive_and_vcs_paths(tmp_path, value):
    with pytest.raises(ValueError):
        workspace(tmp_path).resolve(value, for_write=True)


def test_resolve_accepts_existing_read_and_nonexistent_write_under_root(tmp_path):
    (tmp_path / "notes").mkdir()
    existing = tmp_path / "notes" / "today.md"
    existing.write_text("hello", encoding="utf-8")
    paths = workspace(tmp_path)

    assert paths.resolve("notes/today.md") == existing.resolve()
    assert paths.resolve("notes/new.md", for_write=True) == tmp_path / "notes" / "new.md"
    assert paths.display(existing) == "notes/today.md"
    with pytest.raises(ValueError):
        paths.resolve("notes/missing.md")


@pytest.mark.parametrize("value", ["notes/new.md.", "notes/new.md "])
def test_resolve_rejects_windows_trimmed_write_spelling_on_every_platform(tmp_path, value):
    (tmp_path / "notes").mkdir()

    with pytest.raises(ValueError, match="canonical"):
        workspace(tmp_path).resolve(value, for_write=True)


@pytest.mark.skipif(os.name != "nt", reason="Windows normalizes trailing dots and spaces")
@pytest.mark.parametrize("alias", [".git.", ".git "])
def test_resolve_rejects_windows_alias_of_sensitive_directory(tmp_path, alias):
    (tmp_path / ".git").mkdir()

    with pytest.raises(ValueError):
        workspace(tmp_path).resolve(alias)


@pytest.mark.skipif(os.name != "nt", reason="Windows normalizes trailing dots and spaces")
def test_resolve_rejects_windows_alias_of_ignored_file(tmp_path):
    (tmp_path / ".gitignore").write_text("secret.md\n", encoding="utf-8")
    (tmp_path / "secret.md").write_text("private", encoding="utf-8")

    with pytest.raises(ValueError):
        workspace(tmp_path).resolve("secret.md.")


@pytest.mark.skipif(os.name != "nt", reason="8.3 aliases are a Windows filesystem feature")
def test_resolve_rejects_windows_short_name_alias_of_sensitive_directory(tmp_path):
    sensitive = tmp_path / ".git"
    sensitive.mkdir()
    buffer = ctypes.create_unicode_buffer(32_768)
    length = ctypes.windll.kernel32.GetShortPathNameW(str(sensitive), buffer, len(buffer))
    if length == 0 or "~" not in Path(buffer.value).name:
        pytest.skip("8.3 short names are disabled on this volume")

    with pytest.raises(ValueError):
        workspace(tmp_path).resolve(Path(buffer.value).name)


@pytest.mark.skipif(os.name != "nt", reason="Case-only aliases are Windows-specific")
def test_resolve_allows_case_only_windows_spelling(tmp_path):
    selected = tmp_path / "MixedCase.txt"
    selected.write_text("ok", encoding="utf-8")

    assert workspace(tmp_path).resolve("MIXEDCASE.TXT") == selected.resolve()


def test_resolve_rejects_link_that_escapes_workspace(tmp_path):
    outside = tmp_path.parent / (tmp_path.name + "-outside")
    outside.mkdir()
    link = tmp_path / "linked"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Creating links requires Windows developer mode")

    with pytest.raises(ValueError):
        workspace(tmp_path).resolve("linked/secret.txt", for_write=True)


def test_walk_respects_gitignore_agentignore_depth_and_file_limit(tmp_path):
    (tmp_path / ".gitignore").write_text("ignored.txt\nbuild/\n", encoding="utf-8")
    (tmp_path / ".agentignore").write_text("private/**\n", encoding="utf-8")
    for relative in (
        "visible/a.txt",
        "visible/b.txt",
        "ignored.txt",
        "build/output.txt",
        "private/secret.txt",
        "deep/one/two/three.txt",
    ):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(relative, encoding="utf-8")
    paths = workspace(tmp_path)

    shallow = tuple(paths.display(item) for item in paths.walk(max_files=10, max_depth=2))
    bounded = tuple(paths.display(item) for item in paths.walk(max_files=1, max_depth=10))

    assert shallow == (".agentignore", ".gitignore", "visible/a.txt", "visible/b.txt")
    assert bounded == (".agentignore",)
    with pytest.raises(ValueError):
        paths.resolve("ignored.txt")
    with pytest.raises(ValueError):
        paths.resolve("private/secret.txt")


def test_nested_and_live_ignore_rules_apply_to_direct_reads_and_walk(tmp_path):
    nested = tmp_path / "nested"
    nested.mkdir()
    ignored = nested / "secret.txt"
    ignored.write_text("private", encoding="utf-8")
    ignore = nested / ".gitignore"
    ignore.write_text("secret.txt\n", encoding="utf-8")
    paths = workspace(tmp_path)

    with pytest.raises(ValueError, match="ignored"):
        paths.resolve("nested/secret.txt")
    assert "nested/secret.txt" not in {paths.display(item) for item in paths.walk()}

    ignore.write_text("", encoding="utf-8")
    assert paths.resolve("nested/secret.txt") == ignored.resolve()


def test_normalization_equivalent_siblings_use_the_opened_entry_for_visibility(tmp_path):
    nfc = tmp_path / "é.txt"
    nfd = tmp_path / "e\u0301.txt"
    nfc.write_text("public", encoding="utf-8")
    nfd.write_text("private", encoding="utf-8")
    if nfc.samefile(nfd):
        pytest.skip("Filesystem normalizes Unicode filenames")
    (tmp_path / ".gitignore").write_text("e\u0301.txt\n", encoding="utf-8")
    paths = workspace(tmp_path)

    assert paths.resolve("é.txt").samefile(nfc)
    assert paths.resolve("e\u0301.txt").samefile(nfc)
    walked = paths.walk()
    assert any(item.samefile(nfc) for item in walked)
    assert not any(item.samefile(nfd) for item in walked)


def test_protected_service_data_is_not_visible_inside_workspace(tmp_path):
    protected = tmp_path / ".harness-local"
    protected.mkdir()
    (protected / "artifact.txt").write_text("private", encoding="utf-8")
    paths = WorkspacePaths(WorkspaceConfig("project", tmp_path.resolve()), protected=(protected,))

    with pytest.raises(ValueError):
        paths.resolve(".harness-local/artifact.txt")
    assert ".harness-local/artifact.txt" not in {
        paths.display(item) for item in paths.walk(max_files=10)
    }


def test_workspace_identity_and_display_use_canonical_windows_path_semantics(tmp_path):
    root = tmp_path / "Café"
    root.mkdir()
    selected = root / "Résumé.txt"
    selected.write_text("ok", encoding="utf-8")
    paths = WorkspacePaths(WorkspaceConfig("project", root))

    assert paths.display(paths.resolve("Résumé.txt")) == "Résumé.txt"
    if os.name == "nt":
        assert paths.display(Path(str(selected).upper())) == "Résumé.txt"


def test_walk_rejects_invalid_bounds(tmp_path):
    paths = workspace(tmp_path)
    with pytest.raises(ValueError):
        paths.walk(max_files=0)
    with pytest.raises(ValueError):
        paths.walk(max_depth=101)
