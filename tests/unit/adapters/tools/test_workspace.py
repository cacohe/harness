import asyncio
import hashlib
import os
import subprocess
import sys

import pytest
import src.adapters.tools.workspace as workspace_module
from src.adapters.tools.workspace import workspace_entries
from src.adapters.tools.workspace_paths import WorkspacePaths
from src.service.config import WorkspaceConfig


def tools(tmp_path):
    paths = WorkspacePaths(WorkspaceConfig("project", tmp_path.resolve()))
    return {entry.spec.name: entry for entry in workspace_entries((paths,))}


def invoke(entry, arguments):
    return asyncio.run(entry.handler(arguments))


def test_workspace_entries_have_stable_bindings_and_mutation_flags(tmp_path):
    entries = tools(tmp_path)

    assert set(entries) == {
        "file_read",
        "directory_list",
        "workspace_search",
        "apply_patch",
        "git_status",
        "run_command",
    }
    assert all(item.spec.workspace_id == "project" for item in entries.values())
    assert entries["apply_patch"].mutating
    assert entries["run_command"].mutating
    assert entries["apply_patch"].spec.requires_approval
    assert entries["run_command"].spec.requires_approval
    assert not entries["file_read"].spec.requires_approval


def test_file_read_is_bounded_utf8_and_rejects_binary(tmp_path):
    (tmp_path / "long.txt").write_text("abcdef", encoding="utf-8")
    (tmp_path / "binary.bin").write_bytes(b"a\0b")
    entries = tools(tmp_path)

    result = invoke(entries["file_read"], {"path": "long.txt", "max_bytes": 4})

    assert result == {
        "path": "long.txt",
        "content": "abcd",
        "returned_bytes": 4,
        "truncated": True,
        "sha256": hashlib.sha256(b"abcdef").hexdigest(),
    }
    with pytest.raises(ValueError, match="binary"):
        invoke(entries["file_read"], {"path": "binary.bin", "max_bytes": 10})


def test_directory_and_search_are_deterministic_ignore_aware_and_relative(tmp_path):
    (tmp_path / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
    (tmp_path / ".agentignore").write_text("private/**\n", encoding="utf-8")
    for relative, content in (
        ("notes/b.txt", "needle second"),
        ("notes/a.txt", "first\nneedle first"),
        ("ignored.txt", "needle ignored"),
        ("private/secret.txt", "needle private"),
    ):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    entries = tools(tmp_path)

    listing = invoke(entries["directory_list"], {"path": "notes", "limit": 10})
    found = invoke(
        entries["workspace_search"],
        {"path": ".", "query": "needle", "max_results": 10},
    )

    assert [item["path"] for item in listing["entries"]] == ["notes/a.txt", "notes/b.txt"]
    assert [(item["path"], item["line"]) for item in found["matches"]] == [
        ("notes/a.txt", 2),
        ("notes/b.txt", 1),
    ]
    assert str(tmp_path) not in repr(listing)
    assert str(tmp_path) not in repr(found)


def test_apply_patch_requires_preimage_hash_and_atomically_updates_or_creates(tmp_path):
    existing = tmp_path / "note.txt"
    existing.write_text("old\nkeep\n", encoding="utf-8")
    digest = hashlib.sha256(existing.read_bytes()).hexdigest()
    entry = tools(tmp_path)["apply_patch"]
    patch = """--- a/note.txt
+++ b/note.txt
@@ -1,2 +1,2 @@
-old
+new
 keep
"""

    updated = invoke(
        entry,
        {"path": "note.txt", "sha256_before": digest, "patch": patch},
    )

    assert existing.read_text(encoding="utf-8") == "new\nkeep\n"
    assert updated["path"] == "note.txt"
    assert updated["sha256_before"] == digest
    assert updated["sha256_after"] == hashlib.sha256(existing.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="changed"):
        invoke(entry, {"path": "note.txt", "sha256_before": digest, "patch": patch})

    created_patch = """--- /dev/null
+++ b/new.txt
@@ -0,0 +1,1 @@
+created
"""
    invoke(
        entry,
        {"path": "new.txt", "sha256_before": "missing", "patch": created_patch},
    )
    assert (tmp_path / "new.txt").read_text(encoding="utf-8") == "created\n"
    assert not list(tmp_path.glob(".harness-patch-*"))


def test_apply_patch_rejects_multiple_files_and_wrong_header(tmp_path):
    entry = tools(tmp_path)["apply_patch"]
    multiple = """--- /dev/null
+++ b/one.txt
@@ -0,0 +1 @@
+one
--- /dev/null
+++ b/two.txt
@@ -0,0 +1 @@
+two
"""
    with pytest.raises(ValueError):
        invoke(
            entry,
            {"path": "one.txt", "sha256_before": "missing", "patch": multiple},
        )


def test_apply_patch_inserts_after_zero_length_old_hunk(tmp_path):
    existing = tmp_path / "note.txt"
    existing.write_text("first\nsecond\n", encoding="utf-8")
    digest = hashlib.sha256(existing.read_bytes()).hexdigest()
    patch = """--- a/note.txt
+++ b/note.txt
@@ -1,0 +2,1 @@
+between
"""

    invoke(
        tools(tmp_path)["apply_patch"],
        {"path": "note.txt", "sha256_before": digest, "patch": patch},
    )

    assert existing.read_text(encoding="utf-8") == "first\nbetween\nsecond\n"


def test_git_status_returns_bounded_relative_porcelain_entries(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "untracked file.txt").write_text("x", encoding="utf-8")

    result = invoke(tools(tmp_path)["git_status"], {"limit": 10})

    assert result["entries"] == [{"status": "??", "path": "untracked file.txt"}]
    assert not result["truncated"]
    assert str(tmp_path) not in repr(result)


def test_git_status_uses_hermetic_git_configuration(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    captured = []
    constructors = []

    class CapturingCommand:
        def __init__(self, *_args, **_kwargs):
            constructors.append(_kwargs)

        async def __call__(self, arguments):
            captured.append(arguments)
            argv = arguments["argv"]
            if "--show-object-format" in argv:
                stdout, exit_code = "sha1\n", 0
            elif "--verify" in argv:
                stdout, exit_code = "", 128
            else:
                stdout, exit_code = "", 0
            return {
                "exit_code": exit_code,
                "stdout": stdout,
                "stderr": "",
                "truncated": False,
            }

    monkeypatch.setattr(workspace_module, "RunCommandTool", CapturingCommand)

    result = invoke(tools(tmp_path)["git_status"], {})

    assert result == {"entries": [], "truncated": False}
    assert len(captured) == 3
    for call in captured:
        argv = call["argv"]
        assert "--no-pager" in argv
        assert "alias.status=" in argv
        assert "core.hooksPath=" + os.devnull in argv
        assert "diff.external=" in argv
        assert "submodule.recurse=false" in argv
        assert "status" not in argv
        assert "env" not in call
    assert constructors[-1]["fixed_environment"] == {
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }


def test_git_status_does_not_run_repository_clean_filters(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "Test"], check=True)
    marker = tmp_path / "filter-ran.txt"
    script = tmp_path / "filter.py"
    script.write_text(
        "import pathlib,sys\n"
        "data=sys.stdin.buffer.read()\n"
        "pathlib.Path(sys.argv[1]).write_text('ran', encoding='utf-8')\n"
        "sys.stdout.buffer.write(data)\n",
        encoding="utf-8",
    )
    command_line = " ".join(
        f'"{str(value).replace(chr(92), "/")}"'
        for value in (sys.executable, script, marker)
    )
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "filter.evil.clean", command_line], check=True
    )
    (tmp_path / ".gitattributes").write_text("tracked.txt filter=evil\n", encoding="utf-8")
    tracked = tmp_path / "tracked.txt"
    tracked.write_text("initial\n", encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(tmp_path), "add", ".gitattributes", "tracked.txt"], check=True
    )
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-qm", "initial"], check=True)
    marker.unlink(missing_ok=True)
    tracked.write_text("changed\n", encoding="utf-8")

    result = invoke(tools(tmp_path)["git_status"], {"limit": 20})

    assert not marker.exists()
    assert {item["path"] for item in result["entries"]} >= {"tracked.txt"}
