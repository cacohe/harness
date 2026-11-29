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
