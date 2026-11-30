import asyncio
import json
import os
import sys
import time

import pytest
from src.adapters.tools.command import RunCommandTool
from src.adapters.tools.local import ToolReportedError
from src.adapters.tools.workspace_paths import WorkspacePaths
from src.service.config import WorkspaceConfig


def command(tmp_path, **kwargs):
    return RunCommandTool(WorkspacePaths(WorkspaceConfig("project", tmp_path.resolve())), **kwargs)


def test_command_uses_literal_argv_workspace_cwd_and_allowlisted_environment(tmp_path):
    (tmp_path / "sub").mkdir()
    os.environ["HARNESS_TEST_SECRET"] = "must-not-leak"
    script = (
        "import json,os,sys; "
        "print(json.dumps({'arg':sys.argv[1],'cwd':os.path.basename(os.getcwd()),"
        "'allowed':os.getenv('NO_COLOR'),'secret':os.getenv('HARNESS_TEST_SECRET')}))"
    )

    result = asyncio.run(
        command(tmp_path)(
            {
                "argv": [sys.executable, "-c", script, "& echo shell-expanded"],
                "cwd": "sub",
                "env": {"NO_COLOR": "1"},
            }
        )
    )

    payload = json.loads(result["stdout"])
    assert result["exit_code"] == 0
    assert payload == {
        "arg": "& echo shell-expanded",
        "cwd": "sub",
        "allowed": "1",
        "secret": None,
    }
    assert "shell-expanded\r\n" not in result["stdout"]


def test_command_rejects_outside_cwd_and_environment_not_on_allowlist(tmp_path):
    tool = command(tmp_path)
    with pytest.raises(ValueError):
        asyncio.run(tool({"argv": [sys.executable, "-V"], "cwd": "../outside"}))
    with pytest.raises(ValueError):
        asyncio.run(
            tool(
                {
                    "argv": [sys.executable, "-V"],
                    "env": {"API_TOKEN": "secret"},
                }
            )
        )


def test_command_allows_hermetic_git_environment_controls(tmp_path):
    names = (
        "GIT_ATTR_NOSYSTEM",
        "GIT_CONFIG_GLOBAL",
        "GIT_CONFIG_NOSYSTEM",
        "GIT_TERMINAL_PROMPT",
    )
    script = "import json,os; print(json.dumps({name:os.getenv(name) for name in " + repr(names) + "}))"
    selected = {
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }

    result = asyncio.run(command(tmp_path)({"argv": [sys.executable, "-c", script], "env": selected}))

    assert json.loads(result["stdout"]) == selected


def test_command_output_is_bounded_while_process_is_fully_drained(tmp_path):
    result = asyncio.run(
        command(tmp_path, max_output_bytes=32)(
            {
                "argv": [
                    sys.executable,
                    "-c",
                    "import sys; print('o'*100); print('e'*100,file=sys.stderr)",
                ]
            }
        )
    )

    assert result["exit_code"] == 0
    assert result["truncated"]
    assert len(result["stdout"].encode()) <= 32
    assert len(result["stderr"].encode()) <= 32


def test_command_timeout_terminates_descendant_process(tmp_path):
    marker = tmp_path / "descendant.txt"
    child = "import pathlib,time,sys; time.sleep(.6); pathlib.Path(sys.argv[1]).write_text('bad')"
    parent = (
        "import subprocess,sys,time; "
        f"subprocess.Popen([sys.executable,'-c',{child!r},sys.argv[1]]); time.sleep(20)"
    )
    tool = command(tmp_path, timeout_seconds=0.1)

    with pytest.raises(ToolReportedError) as caught:
        asyncio.run(tool({"argv": [sys.executable, "-c", parent, str(marker)]}))
    assert "timed_out" in caught.value.detail
    time.sleep(1)
    assert not marker.exists()


def test_command_cancellation_terminates_descendant_process(tmp_path):
    marker = tmp_path / "cancel-descendant.txt"
    ready = tmp_path / "ready.txt"
    child = "import pathlib,time,sys; time.sleep(.6); pathlib.Path(sys.argv[1]).write_text('bad')"
    parent = (
        "import pathlib,subprocess,sys,time; pathlib.Path(sys.argv[1]).write_text('ready'); "
        f"subprocess.Popen([sys.executable,'-c',{child!r},sys.argv[2]]); time.sleep(20)"
    )

    async def scenario():
        task = asyncio.create_task(
            command(tmp_path, timeout_seconds=30)(
                {"argv": [sys.executable, "-c", parent, str(ready), str(marker)]}
            )
        )
        for _ in range(100):
            if ready.exists():
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    time.sleep(1)
    assert ready.exists()
    assert not marker.exists()
