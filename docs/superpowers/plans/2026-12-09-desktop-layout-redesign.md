# Desktop Layout Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the Electron desktop UI a compact session rail, focused task conversation, and accessible run details on demand.

**Architecture:** Recompose the existing React renderer without changing service APIs. Keep panel persistence in Electron preferences and style the three regions responsively. Preserve the existing conversation and settings controllers.

**Tech Stack:** React 19, TypeScript, CSS, Vitest, Electron CommonJS preferences.

**Spec:** `docs/superpowers/specs/2026-12-09-desktop-layout-redesign.md`

## Global Constraints

- Change only the desktop product surface and its checked-in packaged assets; do not edit the old web renderer.
- Preserve session drafts, approval decisions, model settings, theme choices, and Electron security behavior.
- Match the 360 px minimum window width without losing the composer or a route to either panel.

## Review Focus

- A restored explicit details-panel preference must take precedence over the new-install default.
- A pending approval must remain actionable while the details panel is closed.
- A long project root or session title must not force horizontal overflow.
- Escape must close only an open overlay and return focus to its control.
- A failed send must leave its draft untouched.

---

### Task 1: Desktop shell and session navigation

**Files:** `desktop/ui/src/app/App.tsx`, `desktop/ui/src/app/DesktopContext.tsx`, `desktop/ui/src/app/app.css`, `desktop/ui/src/workbench/SessionPane.tsx`, `desktop/ui/src/app/DesktopFlow.test.tsx`

**Interfaces:** App passes existing session controller to Workbench; DesktopContext continues reading `/v1/context`.

- [ ] Add or update a renderer test for a compact shell that still exposes project, model, appearance, and settings actions; watch it fail.
- [ ] Recompose the shell and session rail using the existing controls and data.
- [ ] Run the focused test, then the renderer suite, and commit the task.

### Task 2: Workbench header and panel behavior

**Files:** `desktop/ui/src/workbench/Workbench.tsx`, `desktop/ui/src/workbench/workbench.css`, `desktop/preferences.cjs`, `desktop/preferences.test.cjs`, `desktop/ui/src/workbench/Workbench.test.tsx`

**Interfaces:** Workbench keeps its existing props and draft state. Electron preferences still expose `getPanel` and `setPanel`.

- [ ] Add failing tests for selected title and textual status, panel controls, a fresh-install closed details panel, saved choices, and Escape focus restoration.
- [ ] Implement the desktop toolbar, panel layout, responsive overlay behavior, and preference default.
- [ ] Run focused tests and full renderer and Electron preference tests; commit the task.

### Task 3: Conversation and run detail presentation

**Files:** `desktop/ui/src/workbench/ConversationPane.tsx`, `desktop/ui/src/workbench/RunFeedback.tsx`, `desktop/ui/src/workbench/RunContextPane.tsx`, `desktop/ui/src/workbench/workbench.css`, their existing tests.

**Interfaces:** Keep the existing submit, decide, cancel, and settings callbacks; no new backend endpoint.

- [ ] Add failing tests for visible run feedback and approval with closed details, plus draft preservation through the new layout.
- [ ] Style the message flow, grouped tool activity, composer, and inspector without changing API semantics.
- [ ] Run focused tests and the full renderer suite; commit the task.

### Task 4: Build and package verification

**Files:** `src/desktop/ui_dist/**`.

- [ ] Run renderer typecheck, lint, tests, and build; run Electron preference tests.
- [ ] Replace the checked-in desktop UI distribution with the verified build and confirm byte-for-byte agreement with a fresh build.
- [ ] Inspect the diff for desktop-only scope, commit packaged assets, and perform a final branch review.
