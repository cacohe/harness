# Windows Desktop Preview Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an installable Windows x64 Harness preview that runs without Python, uv, Node.js, or Electron installed by the user.

**Architecture:** Keep Python as lifecycle owner. PyInstaller freezes a dedicated desktop entry point; that process launches the Electron executable installed beside it. electron-builder creates a per-user NSIS installer whose shortcuts target the frozen backend. A Windows CI workflow builds and smoke-checks the artifact.

**Tech Stack:** Python 3.11, PyInstaller 6.16.0, Electron 45.6.1, electron-builder 26.0.12, NSIS, GitHub Actions Windows runners.

**Spec:** `docs/superpowers/specs/2026-12-08-windows-desktop-preview-design.md`

## Global Constraints

- Windows x64 preview only. Do not introduce a requirement for Python, uv, Node.js, or Electron on the installed user's machine.
- Keep `%APPDATA%/harness/config.toml` and `%LOCALAPPDATA%/harness` data outside the installation. Never place credentials or bootstrap grants in process arguments or logs.
- Existing source `harness desktop` launch stays functional; installer launch owns its service and Electron child and closes both on window exit.
- The workflow runs for relevant pull requests and manual dispatch, uploading an unsigned internal artifact and checksum. It must not automatically publish a public release.
- User cancellation of the first-run settings dialog exits without a service or stale window; a subsequent launch can retry.

## File structure

- `src/desktop/launcher.py`: select source or frozen Electron binary and create the same bounded child process.
- `src/desktop/packaged_main.py`: frozen entry, default user configuration, dependency/resource self-check, generic startup error dialog.
- `tests/unit/cli/test_desktop.py`, `tests/unit/desktop/test_packaged_main.py`: source/frozen launch and first-run behavior.
- `desktop/package.json`, `desktop/package-lock.json`: pinned electron-builder and NSIS build configuration.
- `desktop/installer.nsh`, `desktop/assets/icon.ico`: installed backend shortcut lifecycle and internal preview icon.
- `scripts/build-windows-desktop.ps1`: deterministic ordering for renderer, frozen backend, and installer build.
- `.github/workflows/windows-desktop.yml`: Windows build and artifact validation.
- `docs/windows-desktop-preview.md`, `docs/local-agent.md`, `README.md`, `README.zh-CN.md`: install, limitations, clean-machine acceptance and developer build instructions.

## Review Focus

- An installed shortcut started from a directory containing `harness.toml` must still use the user's `%APPDATA%` configuration; Task 1 tests this.
- An attacker-controlled sibling `Harness.exe` path or absent executable must not cause an arbitrary program to launch; Task 1 tests the fixed installed layout.
- A failed first-run settings dialog must leave no child service, UI, or credential trace; Task 1 tests the no-start path and the manual acceptance list covers the UI.
- The installer must not include developer dependencies or source renderer files; Task 2 tests the package manifest and Task 3 checks the unpacked layout.
- Build success without a usable Tk/keyring/LiteLLM/resource bundle is misleading; Task 3 runs the frozen self-check before uploading an artifact.

---

### Task 1: Frozen desktop launch and entry

**Files:**
- Modify: `src/desktop/launcher.py`
- Create: `src/desktop/packaged_main.py`
- Modify: `tests/unit/cli/test_desktop.py`
- Create: `tests/unit/desktop/test_packaged_main.py`

**Interfaces:**
- Produces: `installed_electron_executable(backend_executable: Path) -> Path` with fixed `resources/backend` and sibling `Harness.exe` layout.
- Produces: `packaged_main.main(argv: list[str] | None = None) -> int`, with `--self-test` and default `desktop` behavior.
- Consumes: existing `desktop_launcher`, `default_config_path`, `create_default_configuration`, and `src.cli.main.app`.

- [ ] Step 1: Add tests that select the installed `Harness.exe` when `sys.frozen` is true, reject a missing or wrongly located executable, and preserve the current source launch arguments. Add a packaged entry test that uses the `%APPDATA%` default even when CWD contains `harness.toml`; `--self-test` must be read-only and verify the renderer manifest and required imports.
- [ ] Step 2: Run `.venv/bin/python -m pytest -q tests/unit/cli/test_desktop.py tests/unit/desktop/test_packaged_main.py`; expected: new tests fail on missing frozen entry/path behavior.
- [ ] Step 3: Implement the frozen branch in `desktop_launcher` and `packaged_main.main`. Create the default user config only for actual desktop launch. Surface secret-free startup failures through a Windows message box, and do not log the launch URL.
- [ ] Step 4: Run `.venv/bin/python -m pytest -q tests/unit/cli/test_desktop.py tests/unit/desktop/test_packaged_main.py`; expected: all tests pass. Run Ruff and mypy; expected: no errors.
- [ ] Step 5: Commit task files.

### Task 2: Installer build definition

**Files:**
- Modify: `desktop/package.json`, `desktop/package-lock.json`
- Create: `desktop/installer.nsh`, `desktop/assets/icon.ico`, `scripts/build-windows-desktop.ps1`
- Create: `tests/unit/desktop/test_installer_config.py`

**Interfaces:**
- Consumes: Task 1 frozen executable at `desktop/release/backend/HarnessBackend/HarnessBackend.exe`.
- Produces: NSIS installer under `desktop/release/installer/`, with a Start Menu shortcut targeting `resources/backend/HarnessBackend.exe` and no shortcut that opens Electron alone.

- [ ] Step 1: Add tests for the electron-builder file allowlist, x64 NSIS target, per-user installer configuration, backend `extraResources` path, and NSIS shortcut target/uninstall cleanup. Run `.venv/bin/python -m pytest -q tests/unit/desktop/test_installer_config.py`; expected: fail because config and script are missing.
- [ ] Step 2: Pin `electron-builder@26.0.12`, add build configuration and the placeholder icon. Write the NSIS custom install/uninstall shortcut macros. Write the PowerShell build script: verify Windows/x64; build and compare renderer assets; `uv sync --locked --no-dev`; install pinned PyInstaller into that environment; freeze `packaged_main.py` with Tk, LiteLLM, Windows keyring and UI data; then run electron-builder.
- [ ] Step 3: Run `.venv/bin/python -m pytest -q tests/unit/desktop/test_installer_config.py` and `node --test desktop/*.test.cjs`; expected: pass. Run `npm --prefix desktop ci --ignore-scripts` on Linux to validate the lockfile; expected: pass without requiring Electron to launch.
- [ ] Step 4: Commit task files.

### Task 3: Windows artifact gate and user instructions

**Files:**
- Create: `.github/workflows/windows-desktop.yml`, `docs/windows-desktop-preview.md`
- Modify: `docs/local-agent.md`, `README.md`, `README.zh-CN.md`
- Create: `tests/unit/desktop/test_release_workflow.py`

**Interfaces:**
- Consumes: Task 2 build script and installer output.
- Produces: pull-request and manually triggered Windows workflow artifact containing nonempty installer plus SHA-256 file, after frozen `--self-test` and installed layout/shortcut checks.

- [ ] Step 1: Add workflow tests checking the pinned Windows runner, PR and manual triggers, script invocation, frozen `--self-test`, installer size/checksum validation, artifact upload, and absence of automatic release publication. Run `.venv/bin/python -m pytest -q tests/unit/desktop/test_release_workflow.py`; expected: fail while workflow is absent.
- [ ] Step 2: Implement the workflow and preview guide. Document clean-machine installation, first-run model/folder flow, persistence across relaunch/upgrade, uninstall retention, unsigned SmartScreen behavior, and manual signing/public-release gate. Link the guide from both READMEs and distinguish packaged launch from source launch in the local agent guide.
- [ ] Step 3: Run `.venv/bin/python -m pytest -q tests/unit/desktop/test_release_workflow.py`, full Python suite, renderer tests/build, Node desktop tests, Ruff, mypy, and `git diff --check`; expected: pass. On a Windows runner, build the installer and verify the uploaded artifact. Record any manual clean-machine checks not runnable in CI.
- [ ] Step 4: Commit task files and perform whole-branch review against the spec.
