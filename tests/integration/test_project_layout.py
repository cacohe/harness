import ast
import importlib.util
import inspect
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml
from src.application.agent import AgentSession
from src.application.composition import create_development_agent, create_production_agent
from src.core.persistence.journal import RunJournal

ROOT = Path(__file__).resolve().parents[2]
LEGACY_SOURCE_PATHS = (
    "context",
    "demo",
    "llm",
    "mcp",
    "memory",
    "observability",
    "persistence",
    "sandbox",
    "schema",
    "skill",
    "tool",
    "utils",
)
EXPECTED_CORE_PATHS = {
    "__init__.py",
    "ids.py",
    "json_values.py",
    "execution/__init__.py",
    "execution/_driver.py",
    "execution/commands.py",
    "execution/content.py",
    "execution/coordinator.py",
    "execution/errors.py",
    "execution/events.py",
    "execution/projection.py",
    "execution/state.py",
    "execution/state_validation.py",
    "context/__init__.py",
    "context/_skill_values.py",
    "context/contracts.py",
    "context/model.py",
    "context/skills.py",
    "context/support.py",
    "tools/__init__.py",
    "tools/approval.py",
    "tools/contracts.py",
    "tools/policy.py",
    "artifacts/__init__.py",
    "artifacts/contracts.py",
    "artifacts/lifecycle.py",
    "artifacts/validation.py",
    "persistence/__init__.py",
    "persistence/journal.py",
    "persistence/receipt.py",
    "persistence/snapshots.py",
}
FORBIDDEN_CORE_IMPORTS = (
    "src.adapters",
    "src.application",
    "src" + ".config",
    "src" + ".logger",
    "src" + ".context",
    "src" + ".demo",
    "src" + ".llm",
    "src" + ".mcp",
    "src" + ".memory",
    "src" + ".observability",
    "src" + ".persistence",
    "src" + ".sandbox",
    "src" + ".schema",
    "src" + ".skill",
    "src" + ".tool",
    "fastmcp",
    "litellm",
    "sqlite3",
    "docker",
    "pydantic",
)
LEGACY_SYMBOLS = (
    "Snapshot" + "ExecutionStore",
    "Task" + "Repository",
    "src.core." + "loop",
)
LEGACY_DOCUMENT_TERMS = (
    "Session" + "Event",
    "AgentSession." + "chat",
    "AgentSession." + "achat",
    "Agent." + "aclose",
    "Snapshot" + "ExecutionStore",
    "Task" + "Repository",
    "SQLite schema " + "v2",
    "Migration from " + "v1",
)
ALLOWED_CORE_IMPORT_CYCLES = {
    ("src.core.execution.state", "src.core.execution.state_validation"),
}


def _resolved_imports(path: Path, root: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    relative = path.relative_to(root).with_suffix("")
    package = ".".join(relative.parts[:-1])
    imports: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                name = "." * node.level + (node.module or "")
                try:
                    module = importlib.util.resolve_name(name, package)
                except (ImportError, ValueError):
                    module = name
            else:
                module = node.module or ""
            imports.extend((node.lineno, f"{module}.{alias.name}") for alias in node.names)
        elif (
            isinstance(node, ast.Call)
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
            and (
                (
                    isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "importlib"
                    and node.func.attr == "import_module"
                )
                or (isinstance(node.func, ast.Name) and node.func.id == "import_module")
            )
        ):
            imports.append((node.lineno, node.args[0].value))
    return imports


def _core_violations(root: Path) -> list[str]:
    violations = []
    for path in (root / "src" / "core").rglob("*.py"):
        for line, module in _resolved_imports(path, root):
            if any(
                module == prefix or module.startswith(f"{prefix}.")
                for prefix in FORBIDDEN_CORE_IMPORTS
            ):
                violations.append(f"{path.relative_to(root)}:{line}:{module}")
    return violations


def _present_legacy_paths(root: Path) -> list[str]:
    return [name for name in LEGACY_SOURCE_PATHS if (root / "src" / name).exists()]


def _core_module_name(path: Path, root: Path) -> str:
    relative = path.relative_to(root / "src").with_suffix("")
    parts = relative.parts[:-1] if relative.name == "__init__" else relative.parts
    return ".".join(("src", *parts))


def _core_runtime_dependencies(path: Path, root: Path, modules: set[str]) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    dependencies: set[str] = set()
    module = _core_module_name(path, root)
    package = module if path.name == "__init__.py" else module.rpartition(".")[0]

    class RuntimeImportVisitor(ast.NodeVisitor):
        def visit_If(self, node: ast.If) -> None:
            is_type_checking = isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING"
            if is_type_checking:
                for child in node.orelse:
                    self.visit(child)
                return
            self.generic_visit(node)

        def visit_Import(self, node: ast.Import) -> None:
            dependencies.update(
                alias.name for alias in node.names if alias.name.startswith("src.core.")
            )

        def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
            imported = node.module or ""
            if node.level:
                try:
                    imported = importlib.util.resolve_name(
                        "." * node.level + imported,
                        package,
                    )
                except (ImportError, ValueError):
                    return
            if not imported.startswith("src.core"):
                return
            if imported in modules:
                dependencies.add(imported)
            dependencies.update(
                candidate
                for alias in node.names
                if (candidate := f"{imported}.{alias.name}") in modules
            )

    RuntimeImportVisitor().visit(tree)
    return dependencies


def _core_import_cycles(root: Path) -> list[tuple[str, ...]]:
    core = root / "src" / "core"
    paths = tuple(core.rglob("*.py"))
    modules = {_core_module_name(path, root) for path in paths}
    graph = {
        _core_module_name(path, root): _core_runtime_dependencies(path, root, modules)
        for path in paths
    }
    cycles: set[tuple[str, ...]] = set()

    def visit(module: str, path: tuple[str, ...]) -> None:
        if module in path:
            start = path.index(module)
            cycle = path[start:] + (module,)
            rotations = [cycle[index:-1] + cycle[:index] for index in range(len(cycle) - 1)]
            cycles.add(min(rotations))
            return
        for dependency in graph.get(module, set()):
            if dependency in graph:
                visit(dependency, path + (module,))

    for module in graph:
        visit(module, ())
    return sorted(cycles)


@pytest.mark.architecture
def test_core_contains_only_harness_mechanism_and_extension_ports():
    core = ROOT / "src" / "core"
    assert {path.relative_to(core).as_posix() for path in core.rglob("*.py")} == (
        EXPECTED_CORE_PATHS
    )
    assert _core_violations(ROOT) == []


@pytest.mark.architecture
def test_core_runtime_import_graph_is_acyclic():
    cycles = set(_core_import_cycles(ROOT))
    assert cycles - ALLOWED_CORE_IMPORT_CYCLES == set()


@pytest.mark.parametrize(
    ("left_import", "right_import"),
    [
        ("from .right import value", "from .left import value"),
        (
            "from src.core.execution import right",
            "from src.core.execution import left",
        ),
    ],
)
def test_core_cycle_gate_resolves_nested_import_forms(
    tmp_path: Path, left_import: str, right_import: str
):
    package = tmp_path / "src" / "core" / "execution"
    package.mkdir(parents=True)
    for parent in (package.parent.parent, package.parent, package):
        (parent / "__init__.py").write_text("", encoding="utf-8")
    (package / "left.py").write_text(f"{left_import}\nvalue = 1\n", encoding="utf-8")
    (package / "right.py").write_text(f"{right_import}\nvalue = 2\n", encoding="utf-8")

    assert set(_core_import_cycles(tmp_path)) == {
        ("src.core.execution.left", "src.core.execution.right")
    }


@pytest.mark.architecture
def test_legacy_architecture_paths_are_physically_absent():
    assert _present_legacy_paths(ROOT) == []
    searchable = [
        ROOT / "src",
        ROOT / "tests",
        ROOT / "README.md",
        ROOT / "docs" / "reliable-runtime.md",
    ]
    violations = []
    for target in searchable:
        paths = target.rglob("*.py") if target.is_dir() else (target,)
        for path in paths:
            text = path.read_text(encoding="utf-8")
            for symbol in LEGACY_SYMBOLS:
                if symbol in text:
                    violations.append(f"{path.relative_to(ROOT)}:{symbol}")
    assert violations == []


def test_legacy_path_gate_rejects_placeholder_namespaces(tmp_path: Path):
    sandbox = tmp_path / "src" / "sandbox"
    sandbox.mkdir(parents=True)
    (sandbox / ".gitkeep").write_text("", encoding="utf-8")

    assert _present_legacy_paths(tmp_path) == ["sandbox"]


def test_reliable_runtime_documents_only_the_async_single_track_api():
    text = (ROOT / "docs" / "reliable-runtime.md").read_text(encoding="utf-8")
    assert [term for term in LEGACY_DOCUMENT_TERMS if term in text] == []
    assert inspect.iscoroutinefunction(create_development_agent)
    assert inspect.iscoroutinefunction(create_production_agent)
    for method in ("submit", "decide_tool_call", "cancel", "close"):
        assert inspect.iscoroutinefunction(getattr(AgentSession, method))
    for removed in ("chat", "achat", "aclose"):
        assert not hasattr(AgentSession, removed)
    assert list(inspect.signature(RunJournal.commit).parameters) == [
        "self",
        "batch",
        "expected_version",
    ]
    assert "RunJournal.commit(batch, expected_version)" in text


def test_public_docs_cover_artifact_and_progressive_skill_boundaries():
    documents = (
        (ROOT / "README.md").read_text(encoding="utf-8"),
        (ROOT / "README.zh-CN.md").read_text(encoding="utf-8"),
        (ROOT / "docs" / "reliable-runtime.md").read_text(encoding="utf-8"),
    )
    for text in documents:
        for claim in (
            "artifact_workspace_id",
            "SkillProvider",
            "load_skill",
            "content_sha256",
            "FilesystemSkillProvider",
        ):
            assert claim in text


@pytest.mark.parametrize(
    "statement",
    [
        "import src.adapters.tools",
        "from src.application import runtime",
        "from src import config",
        "import src" + ".schema.execution",
        "import src" + ".persistence.sqlite",
        "import litellm",
        "import sqlite3",
        "importlib.import_module('src" + ".demo.agent')",
    ],
)
@pytest.mark.architecture
def test_core_gate_rejects_concrete_and_legacy_dependencies(tmp_path: Path, statement: str):
    core = tmp_path / "src" / "core"
    core.mkdir(parents=True)
    source = "import importlib\n" if "importlib." in statement else ""
    (core / "probe.py").write_text(f"{source}{statement}\n", encoding="utf-8")
    assert _core_violations(tmp_path)


def test_uv_manages_the_local_agent_entry_point():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert config["project"]["scripts"]["harness"] == "src.cli.main:main"
    assert config["build-system"]["build-backend"] == "setuptools.build_meta"
    assert "dev" in config["dependency-groups"]


def test_native_command_adapter_type_checks_for_linux_ci():
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "--platform",
            "linux",
            "src/adapters/tools/command.py",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stdout + result.stderr


def test_local_agent_docs_cover_safe_workspaces_tools_and_permissions():
    guide = (ROOT / "docs" / "local-agent.md").read_text(encoding="utf-8")
    readmes = (
        (ROOT / "README.md").read_text(encoding="utf-8"),
        (ROOT / "README.zh-CN.md").read_text(encoding="utf-8"),
    )
    for claim in (
        "harness workspace add project",
        "harness workspace remove project",
        "harness config migrate --dry-run",
        "file_read",
        "directory_list",
        "workspace_search",
        "apply_patch",
        "git_status",
        "run_command",
        "harness permission list",
        "harness permission revoke",
        "harness audit list",
        "--remember session",
        "--remember always",
        "读取操作默认允许",
        "写入和命令操作默认需要审批",
        "未分类操作默认拒绝",
        "已经完成的副作用无法撤销",
    ):
        assert claim in guide
    for text in (guide, *readmes):
        assert "0.0.0.0" not in text
        assert "sk-" not in text
        assert 'root = "~' not in text
        assert "shell=True" not in text
        assert '"command": "' not in text
    for readme in readmes:
        assert "docs/local-agent.md" in readme
        assert "permission" in readme.casefold()


def test_ci_bounds_and_isolates_slow_test_suites():
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))
    quality = workflow["jobs"]["quality"]
    assert quality["timeout-minutes"] == 30

    steps = {step.get("name"): step for step in quality["steps"]}
    expected_timeouts = {
        "Run tests": 15,
        "Run filesystem Artifact tests": 10,
        "Run SQLite journal tests": 10,
    }
    for name, timeout in expected_timeouts.items():
        assert steps[name]["timeout-minutes"] == timeout

    main_command = steps["Run tests"]["run"]
    assert "--ignore=tests/unit/adapters/artifacts/test_filesystem_artifacts.py" in main_command
    assert "--ignore=tests/unit/adapters/persistence/test_sqlite_journal.py" in main_command

    artifact_command = steps["Run filesystem Artifact tests"]["run"]
    assert "python -m pytest -vv" in artifact_command
    assert "tests/unit/adapters/artifacts/test_filesystem_artifacts.py" in artifact_command

    sqlite_command = steps["Run SQLite journal tests"]["run"]
    assert "python -m pytest -vv" in sqlite_command
    assert "tests/unit/adapters/persistence/test_sqlite_journal.py" in sqlite_command
