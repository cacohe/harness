# Codex-style Desktop Workflow Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the Harness Electron app into a project-oriented coding workspace with complete session management, live execution, and code review.

**Architecture:** Persist project association and management metadata in the existing SQLite control store. Extend the authenticated local API and enforce project scope in both advertised tool specs and execution. Build the renderer around server-backed session queries and live run projections; Electron remains a narrow bridge for native UI behavior.

**Tech Stack:** Python 3.11+, FastAPI, SQLite, pytest; React 19, TypeScript, Vitest; Electron 45.

**Spec:** `docs/superpowers/specs/2026-12-09-codex-desktop-workflow-design.md`

## Global Constraints

- Work from `codex/desktop-codex-workflow`, branched from local `main` at `5315abf` after fetching `origin/main`.
- Keep existing unassigned sessions and global tool behavior for them; bind every new Electron session to one authorized workspace.
- Do not modify a web UI. Preserve Electron sandbox, context isolation, and authenticated local API boundaries.
- Do not attribute shared-checkout Git changes to an individual run. Keep outputs bounded and sensitive text out of notifications.
- Rebuild `src/desktop/ui_dist` after renderer changes; the Windows build verifies its hash against the source build.

## Review Focus

1. Old database with thousands of sessions: migration and server search must preserve records and find unloaded matches (Task 1).
2. Removed or forged workspace ID: creation, submission, model tool listing, and execution must reject unauthorized project access (Task 2).
3. Two sessions target one checkout: only one active run may modify it, including while approval is pending (Task 2).
4. SSE reconnect or stale event: activity must not regress or duplicate completed tool batches (Task 6).
5. Git paths, symlinks, large diffs, binary files: changes endpoint must remain read-only, bounded, and project-contained (Task 3).

## File map

- `src/service/control_store.py`, `facade.py`, `serialization.py`, `api.py`: durable session metadata, mutations, queries, and authenticated routes.
- `src/service/composition.py`, `src/application/composition.py`, `src/adapters/tools/router.py`: project-specific tool context and execution guard.
- `src/service/project_changes.py`: bounded read-only Git status/diff implementation.
- `desktop/ui/src/sessions/useSessions.ts`, `desktop/ui/src/api/types.ts`: session query and mutation client contracts.
- `desktop/ui/src/workbench/SessionPane.tsx`, `Workbench.tsx`, `ConversationPane.tsx`, `RunFeedback.tsx`: navigation, activity, and controls; add focused components beside them where needed.
- `desktop/ui/src/api/sse.ts`, `desktop/ui/src/runs/useCurrentRun.ts`: live run projection refresh.
- `desktop/main.cjs`, `preload.cjs`, `preferences.cjs`: hidden native menu, notification bridge, native preferences.
- `src/desktop/ui_dist/**`: checked-in production renderer assets.

---

### Task 1: Durable session organization

**Files:** Modify `src/service/control_store.py`, `src/service/facade.py`, `src/service/serialization.py`, `src/service/api.py`; test `tests/unit/service/test_control_store.py`, `tests/integration/test_service_api.py`.

**Interfaces:** `SessionRecord` gains trailing `workspace_id: str | None = None` and `pinned: bool = False`; `create_session(title=None, workspace_id=None)`; `update_session(session_id, *, title=None, pinned=None, workspace_id=None)` with workspace assignment allowed only once from null; `GET /v1/sessions` adds bounded `q`, `workspace_id`, `sort=recent|title`, existing `archived`, `limit`, `before`; `PATCH /v1/sessions/{id}` updates title/pin or one-time project assignment. Maintain existing archive/restore routes.

- [ ] Write failing migration, title/pin/assignment, search-across-pages, sort/cursor, archive/restore tests; include empty/Unicode/oversized title and cross-profile access.
- [ ] Run targeted pytest and confirm the new tests fail for missing behavior.
- [ ] Add schema migration and store/service/API methods; keep old session response fields while adding `workspace_id` and `pinned`.
- [ ] Run targeted pytest; commit this independently testable service slice.

### Task 2: Project scope and checkout concurrency

**Files:** Modify `src/application/composition.py`, `src/service/composition.py`, `src/service/facade.py`, `src/adapters/tools/router.py`; test `tests/integration/test_production_composition.py`, `tests/integration/test_service_api.py`.

**Interfaces:** `ContextRequestFactory` may return `ContextRequest | Awaitable[ContextRequest]`; service request factory reads durable session workspace and selects specs with matching `workspace_id` plus global specs; `ProjectScopeGateway.execute(ToolRequest)` rejects workspace tools outside session binding before delegation. Service reserves one checkout per active run through terminal settlement; legacy null scope conflicts with every project run.

- [ ] Write failing tests for two granted projects, forged/stale tool call, removed grant, distinct-project concurrent runs, same-project conflict, pending approval, and restart recovery.
- [ ] Run targeted pytest to observe failures.
- [ ] Implement async context request, execution guard, and reservation lifecycle using existing service run state.
- [ ] Run targeted and production composition tests; commit.

### Task 3: Bounded project changes API

**Files:** Create `src/service/project_changes.py`; modify `src/service/facade.py`, `src/service/api.py`; test `tests/unit/service/test_project_changes.py`, `tests/integration/test_service_api.py`.

**Interfaces:** `GET /v1/sessions/{id}/project-changes` returns `{files, truncated}`; `GET /v1/sessions/{id}/project-changes/diff?path=` returns `{path, diff, truncated}`. Only bound, currently granted Git projects are readable. Status caps at 256 paths; diff at 256 KiB; binary and untracked content are not returned.

- [ ] Write failing tests for changed/staged/untracked files, non-Git folder, symlink escape, path traversal, large/binary diff, and wrong-session project.
- [ ] Run targeted pytest to verify failures.
- [ ] Implement argument-safe Git subprocess calls and workspace path validation; add authenticated routes.
- [ ] Run targeted tests and commit.

### Task 4: Renderer session data and actions

**Files:** Modify `desktop/ui/src/api/types.ts`, `desktop/ui/src/sessions/useSessions.ts`; test `desktop/ui/src/sessions/useSessions.test.tsx`, `desktop/ui/src/api/client.test.ts`.

**Interfaces:** Session view adds nullable `workspace_id` and boolean `pinned`. Controller exposes `query`, `setQuery`, `view=active|archived`, `setView`, `sort`, `setSort`, `hasMore`, `loadMore`, `createSession(workspaceId)`, `renameSession`, `pinSession`, `archiveSession`, `restoreSession`, and `assignProject`; mutations reconcile selection and preserve per-session drafts.

- [ ] Write failing decoding, pagination/search, action error, archive fallback, and stale-selection tests.
- [ ] Run focused Vitest to verify failures.
- [ ] Implement server-backed controller and typed mutations; avoid loading the full archive in memory.
- [ ] Run focused tests and commit.

### Task 5: Project sidebar and navigation

**Files:** Modify `desktop/ui/src/app/App.tsx`, `desktop/ui/src/app/DesktopContext.tsx`, `desktop/ui/src/workbench/SessionPane.tsx`, `Workbench.tsx`, `workbench.css`, `app.css`; create focused project picker/session menu components as needed; test `Workbench.test.tsx`, `DesktopFlow.test.tsx`.

**Interfaces:** Pass authorized workspace context to `SessionPane`; render project groups, Unassigned/Unavailable sections, search/filter/sort/pins, per-row actions, archive view, status badges; shortcuts for new, search, next/previous, sidebar. Preserve narrow overlay focus behavior.

- [ ] Write failing tests for one/many/no projects, legacy and removed projects, search actions, rename/assign/pin/archive/restore, keyboard operation, and 360 px overflow.
- [ ] Run focused Vitest to observe failures.
- [ ] Implement navigation components and styles with visible loading/empty/error states.
- [ ] Run focused tests and commit.

### Task 6: Live execution stream and cards

**Files:** Modify `desktop/ui/src/api/sse.ts`, `desktop/ui/src/runs/useCurrentRun.ts`, `desktop/ui/src/workbench/ConversationPane.tsx`, `RunFeedback.tsx`, `RunContextPane.tsx`, `workbench.css`; test `sse.test.ts`, `useCurrentRun.test.tsx`, `Workbench.test.tsx`.

**Interfaces:** `followRun` accepts a bounded `onProjection` callback; refresh projection on increasing journal sequence/version from SSE, debounced; reconcile timeline on settlement. Activity cards show current tool status, safe summaries, artifact links, approval, failure, completion without duplicating historical tool batches.

- [ ] Write failing tests for intermediate SSE states, reconnect, out-of-order events, history handoff, approval, failure, and long summary truncation.
- [ ] Run focused Vitest to observe failures.
- [ ] Implement live projection updates and activity components; preserve send/cancel/approval behavior.
- [ ] Run focused tests and commit.

### Task 7: Changes, artifacts, and desktop attention

**Files:** Create `desktop/ui/src/workbench/ProjectChangesPane.tsx`, artifact action component; modify `Workbench.tsx`, `RunFeedback.tsx`, `desktop/main.cjs`, `desktop/preload.cjs`, `desktop/preferences.cjs`; test renderer and `desktop/preferences.test.cjs` plus focused Electron bridge tests.

**Interfaces:** Project Changes shows bounded file list/diff; artifact actions use authenticated download and safe preview only for supported text types. Notification bridge accepts validated session ID and bounded label, fires for background completion/approval, and focuses the matching session. Preferences store notifications enabled. Native menu uses `autoHideMenuBar` on Windows/Linux while retaining role shortcuts; macOS menu stays native.

- [ ] Write failing tests for Git/non-Git/error/truncated views, artifact preview/download, focused/unfocused notification behavior, menu shortcuts, and persisted opt-out.
- [ ] Run focused tests to observe failures.
- [ ] Implement renderer and Electron bridge with origin/frame validation matching existing IPC handlers.
- [ ] Run focused tests and commit.

### Task 8: Integrated verification and packaging

**Files:** Update `src/desktop/ui_dist/**`; update docs only for discovered behavior changes.

**Interfaces:** No new API. Package assets must match a fresh renderer build byte-for-byte.

- [ ] Run Python service/integration tests, renderer Vitest, Electron tests, TypeScript, ESLint, and production build; resolve failures at their owning task.
- [ ] Inspect normal, narrow, empty, active, archived, approval, and changed-files states in Electron or scripted native-equivalent UI checks.
- [ ] Copy built renderer assets to `src/desktop/ui_dist` and verify file list/hash equality.
- [ ] Run the Windows installer workflow through CI after pushing the work branch; investigate failures before completion.
- [ ] Request one whole-branch review, fix valid findings, then report results and PR URL without merging automatically.
