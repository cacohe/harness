# Desktop Message Copy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Implement the approved compact desktop message copy controls and feedback.

**Architecture:** `ConversationPane` owns per-message copy state and timer. Inline SVGs show copy and success. CSS places the same action in different locations for assistant and user messages; existing preload IPC performs clipboard writes.

**Tech Stack:** React 19, TypeScript, CSS, Vitest, Electron preload.

**Spec:** `docs/superpowers/specs/2026-12-11-desktop-message-copy-design.md`

## Task 1: Behavior tests

- [x] Update `desktop/ui/src/workbench/ConversationCopy.test.tsx` for icon only action, placement, exact copied text, transient success, failure, and overlapping requests.
- [x] Run the focused test and confirm expected failures before implementation.

## Task 2: Desktop renderer

- [x] Implement icon buttons, status reset, cleanup, and screen reader announcements in `ConversationPane.tsx`.
- [x] Style assistant action row, user bubble action, hover/focus/touch behavior and feedback in `workbench.css`.
- [x] Run focused tests and fix failures.

## Task 3: Verify and deliver

- [ ] Run full UI tests, lint, typecheck, build, and browser checks as applicable.
- [ ] Update tracked `src/desktop/ui_dist` from the build and compare it to `desktop/ui/dist`.
- [ ] Review the whole branch, commit, push, and create a PR.

## Review focus

No message text changes, no copy of rendered labels, no persistent success line or layout shift, accessible keyboard/touch actions, and no stale copy result changing a newer state.
