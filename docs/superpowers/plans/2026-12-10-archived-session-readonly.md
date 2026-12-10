# Archived Conversation Read-only Implementation Plan

**Goal:** Make archived conversations explicitly selectable and readable without automatic selection
or mutation access.

**Architecture:** Add an opt-in archived lookup at the control-store boundary, keep active-only
ownership for mutations, and use a dedicated readable ownership path for session-scoped run and
timeline reads. The renderer clears selection on view changes and keeps selected-run failures local.

**Tech Stack:** Python 3.11+, FastAPI, SQLite, React/TypeScript, pytest, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-10-archived-session-readonly-design.md`

## Global Constraints

- Archived sessions are readable only through explicitly read-only paths.
- Switching Active/Archived never auto-selects a destination row.
- Archived submissions, approvals, cancellation, and other mutations remain unavailable.
- A selected-session load failure never removes the sidebar.

## Review Focus

- An archived session with a completed or failed run loads without runtime recovery.
- An empty archived session returns a null current run and an empty timeline.
- Active mutations cannot use the new archived lookup.
- Rapid view changes cannot restore a stale selected session.
- A failed selected-run request leaves both sidebar view buttons usable.

### Task 1: Archived read boundary

**Files:** Modify `src/service/control_store.py`, `src/service/facade.py`; test
`tests/unit/service/test_control_store.py` and `tests/integration/test_service_api.py`.

**Interfaces:** `SQLiteControlStore.get_session(session_id, *, include_archived=False)` and
`LocalAgentService._readable(session_id)` expose archived records only to read methods.

- [ ] Add failing store and API tests for archived current-run/timeline reads and mutation denial.
- [ ] Run the focused tests and confirm the expected 404/None failures.
- [ ] Implement the opt-in lookup and readable facade path; keep mutations active-only.
- [ ] Run focused Python tests to green.

### Task 2: Sidebar deselection and local errors

**Files:** Modify `desktop/ui/src/sessions/useSessions.ts`,
`desktop/ui/src/sessions/useSessions.test.tsx`, and `desktop/ui/src/app/App.tsx` if required.

**Interfaces:** View changes clear `selectedSessionId`, `selectedSession`, and `currentRun`; a selected
run failure is represented by `mutationError` without setting the fatal bootstrap `error`.

- [ ] Add failing renderer tests for no auto-selection, explicit archived selection, and nonfatal run
  failure.
- [ ] Run the focused Vitest file and confirm failures against current behavior.
- [ ] Implement the smallest state-management change and run focused tests to green.

### Task 3: Regression and desktop verification

**Files:** Rebuild `src/desktop/ui_dist/**` from `desktop/ui` after all source tests pass.

- [ ] Run focused and full Python tests, renderer tests, typecheck, lint, Ruff, and mypy.
- [ ] Build the renderer and copy the generated bundle to `src/desktop/ui_dist`.
- [ ] Re-run bundle equality/build checks and inspect the full diff.
- [ ] Start the desktop app and verify Archived opens unselected, an explicit row is read-only, and
  returning to Active remains usable.
