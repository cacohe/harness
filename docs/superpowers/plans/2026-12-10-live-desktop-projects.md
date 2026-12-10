# Live Desktop Projects Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add, select, and remove desktop projects without closing the window or interrupting active tasks.

**Architecture:** A private Electron-to-Python control channel performs native-confirmed folder changes. A service-owned immutable project snapshot replaces startup-captured folder and tool state; new submissions see updates while running steps retain their scope. The renderer presents an in-window project manager.

**Tech Stack:** Python 3.11+, FastAPI, SQLite, Electron CommonJS, React/TypeScript, pytest, Vitest, Node test runner.

**Spec:** `docs/superpowers/specs/2026-12-10-live-desktop-projects-design.md`

## Global Constraints

- Native project mutation is desktop-only; no arbitrary renderer-provided path can grant access.
- Add/remove never exits the workbench or restarts the service; active runs continue.
- Existing unqualified local tool calls remain routeable through real catalog alias entries only to their durable workspace; new tool names are stable across project counts.
- A retained path-to-ID record preserves old human-assigned workspace IDs across removal and regrant.
- Use the existing profile-scoped grant database and workspace path validation. Keep drafts and session project bindings intact.
- Build and package only the Electron renderer, not a web interface.

## Review Focus

- Adding a second folder during a pending tool approval must not redirect the old tool call (Task 2 test).
- Removing a folder during an active or pending run must fail without partial persistence (Task 2 test).
- A renderer calling the project endpoint without native control secret must be rejected (Task 3 test).
- Folder picker cancel and refused consent must produce no grant (Task 4 test).
- Removing and regranting a folder must restore its original session ID without reviving remembered tool permissions (Task 2 test).

---

### Task 1: Native desktop control channel

**Files:** Modify `src/desktop/launcher.py`, `src/service/server.py`, `src/service/api.py`, `desktop/main.cjs`, `desktop/preload.cjs`, `desktop/ui/src/desktop.d.ts`; test `tests/unit/cli/test_desktop.py` and a new Node test for native project IPC helpers.

**Interfaces:** Python launcher passes a random native secret alongside the launch URL through stdin; `create_app(..., native_control_secret: str | None)` checks it on project mutations in Task 3. Preload exposes `chooseProject(token)` and `removeProject(token, workspaceId)`; Electron main owns OS dialogs and loopback calls. The renderer passes its desktop bearer to Electron main only for the fixed loopback request; the native secret remains main-process-only.

- [ ] Add a failing launcher test proving the Python host and Electron main share a native secret separately from the URL; run it and confirm failure.
- [ ] Extend the stdin launch envelope and origin-checked IPC; main opens the folder picker/confirmation and calls only fixed loopback routes. Verify cancel has no side effect and secret never reaches the renderer.
- [ ] Run targeted Python and Node tests, Ruff, mypy, and commit.

### Task 2: Live service registry and grants

**Files:** Create `src/service/project_registry.py`; modify `src/service/composition.py`, `src/service/facade.py`, `src/adapters/tools/router.py`, `src/adapters/tools/workspace.py`, `src/service/control_store.py`; tests `tests/integration/test_service_api.py`, `tests/integration/test_service_composition.py`, and focused unit tests.

**Interfaces:** `LocalAgentService.add_project(root: Path) -> WorkspaceConfig` and `remove_project(workspace_id: str) -> None`; `ProjectRegistry.snapshot` is immutable and provides workspaces, specs, and routing. Context requests and dispatch consume the snapshot. Active legacy unassigned runs block grant changes. The store atomically removes one grant and revokes its remembered rules, retaining the original path-to-ID mapping.

- [ ] Write failing tests for live add, duplicate folder, newly bound session tools, cross-project denial, and legacy unqualified tool calls during a second add. Observe the failures.
- [ ] Implement registry snapshot preparation, profile-scoped persistence, stable names/aliases, and atomic publication; make the tests green.
- [ ] Write failing tests for removal with active or pending runs, concurrent submit/removal, revoked permissions, and same-path regrant with a human-assigned ID; implement and verify.
- [ ] Run the service integration suite, Ruff, mypy, and commit.

### Task 3: Desktop project API

**Files:** Modify `src/service/api.py`, `src/service/auth.py` as needed; test `tests/integration/test_service_api.py`.

**Interfaces:** `POST /v1/projects` with native-selected absolute root; `DELETE /v1/projects/{workspace_id}`. Both require desktop credentials and `X-Harness-Native-Control`; `/v1/context` reads the current registry.

- [ ] Write failing tests for desktop/native authorization, input validation, add/delete responses, context refresh, and profile isolation. Observe failures.
- [ ] Implement bounded endpoints and error responses; make tests green.
- [ ] Run API tests and commit.

### Task 4: In-window project manager

**Files:** Create `desktop/ui/src/app/ProjectsPanel.tsx` and tests; modify `desktop/ui/src/app/App.tsx`, `desktop/ui/src/workbench/SessionPane.tsx`, `desktop/ui/src/app/DesktopContext.tsx`, `desktop/ui/src/app/app.css`, plus `desktop/ui/src/desktop.d.ts`.

**Interfaces:** Native `chooseProject`/`removeProject` calls return the updated project or cancellation. `App` refreshes `/v1/context` after success and preserves the selected conversation and draft.

- [ ] Write failing renderer tests for the panel, add/cancel/remove, focus/keyboard, list refresh, unavailable conversations, and no `openSettings` call. Observe failures.
- [ ] Implement the panel and sidebar entry point; keep advanced settings distinct. Make tests green.
- [ ] Run Vitest, ESLint, TypeScript, and commit.

### Task 5: Integrated packaging and review

**Files:** Update `src/desktop/ui_dist/**` and docs for the new project flow.

- [ ] Run the full Python suite, renderer suite, native Node tests, Ruff format/check, mypy, TypeScript, ESLint, and production renderer build.
- [ ] Copy `desktop/ui/dist` to `src/desktop/ui_dist` and verify exact equality; inspect the desktop project's normal and narrow layouts.
- [ ] Request one whole-branch code review and fix important findings.
- [ ] Push the dedicated branch, open a PR, and verify Windows installer CI. Do not merge the PR automatically.
