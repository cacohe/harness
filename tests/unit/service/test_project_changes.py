import asyncio
import subprocess
import sys

import pytest
from src.service.project_changes import project_changes, project_diff


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def test_project_changes_status_and_bounded_diff(tmp_path):
    async def scenario():
        git(tmp_path, "init", "-q")
        (tmp_path / "tracked.txt").write_text("before\n")
        git(tmp_path, "add", "tracked.txt")
        git(
            tmp_path,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-qm",
            "initial",
        )
        (tmp_path / "tracked.txt").write_text("after\n")
        (tmp_path / "new.txt").write_text("private untracked content\n")
        changes = await project_changes(tmp_path)
        assert {item["path"] for item in changes["files"]} == {"tracked.txt", "new.txt"}
        assert "after" in (await project_diff(tmp_path, "tracked.txt"))["diff"]
        assert (await project_diff(tmp_path, "new.txt"))["diff"] == ""
        with pytest.raises(ValueError):
            await project_diff(tmp_path, "../secret.txt")
        with pytest.raises(ValueError):
            await project_diff(tmp_path, "missing.txt")

    asyncio.run(scenario())


def test_project_changes_requires_git_root(tmp_path):
    with pytest.raises(ValueError):
        asyncio.run(project_changes(tmp_path))


def test_project_changes_omits_binary_content(tmp_path):
    async def scenario():
        project = tmp_path / "project"
        project.mkdir()
        git(project, "init", "-q")
        (project / "binary.dat").write_bytes(b"before\0data")
        git(project, "add", "binary.dat")
        git(
            project,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-qm",
            "initial",
        )
        (project / "binary.dat").write_bytes(b"after\0private-data")
        assert (await project_diff(project, "binary.dat"))["diff"] == ""

    asyncio.run(scenario())


def test_project_changes_omits_symlink_targets(tmp_path):
    async def scenario():
        project = tmp_path / "project"
        project.mkdir()
        git(project, "init", "-q")
        (tmp_path / "outside.txt").write_text("secret outside")
        try:
            (project / "outside.txt").symlink_to(tmp_path / "outside.txt")
        except OSError as error:
            if sys.platform == "win32" and getattr(error, "winerror", None) == 1314:
                pytest.skip("Windows symlink privilege is unavailable")
            raise
        changes = await project_changes(project)
        assert "outside.txt" not in {item["path"] for item in changes["files"]}
        with pytest.raises(ValueError):
            await project_diff(project, "outside.txt")

    asyncio.run(scenario())
