# Conversation Workbench Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the authenticated shell into the selected conversation workbench with sessions, bounded history, message submission, committed run updates, recovery, cancellation, and cross-session attention.

**Architecture:** The service exposes existing authenticated transcript interactions through a bounded timeline projection and keeps the Run API authoritative. The React client uses a three-pane workbench, fetch-based SSE with cursor reconnect, and deterministic session selection: approval-blocked, active, remembered, newest, then empty state.

**Tech Stack:** Python 3.11, FastAPI, existing `ConversationReader`, React, TypeScript, CSS, Vitest, Testing Library, Playwright

**Spec:** `docs/superpowers/specs/2026-12-01-local-web-ui-design.md`

## Global Constraints

- This plan starts only after `2026-12-01-local-web-ui-foundation.md` passes its completion gate.
- Timeline pagination uses existing interaction boundaries: a message or a complete assistant tool batch with all results.
- Timeline endpoints read through `ConversationReader.read_page()` and never materialize complete Session history.
- Raw tool arguments and tool-result content never enter structured browser projections.
- User-authored messages and committed assistant text are displayed as user-visible free text and are not advertised as secret-scanned.
- Current Run API plus committed SSE events remain authoritative; stream delivery alone never proves a mutation committed.
- Native `EventSource` is forbidden because it cannot attach the Bearer header; use authenticated `fetch()` streaming.
- No token-delta streaming, synthetic transport output, automatic mutation retry, or duplicate runtime state machine.
- The selected desktop layout is sessions left, conversation center, collapsible run context right.
- Attention in another session shows a persistent badge but never forces navigation.

## Review Focus

- Timeline cursors at tool-batch boundaries must never orphan a tool result or repeat half a batch; Task 1 tests first/last page boundaries.
- An interrupted SSE connection after the server committed but before the browser saw the event must reconcile without resubmitting; Task 4 tests this ambiguity.
- Two tabs or CLI plus browser may change a run concurrently; Tasks 3 and 4 test `409` refresh behavior and never replay mutations.
- A remembered session may be archived or deleted between page loads; Task 2 tests the exact fallback selection order.
- Another session entering `waiting_approval` while the user types must show attention without stealing focus or navigation; Task 5 tests this state transition.

---

## File Structure

- `src/service/timeline.py`: safe timeline projection from existing `ConversationInteraction` values.
- `src/service/facade.py`: ownership-checked bounded timeline access.
- `src/service/api.py`: authenticated timeline endpoint.
- `src/service/serialization.py`: shared safe tool-name and approval projection helpers.
- `web/src/api/types.ts`: runtime-decoded session, timeline, run, event, and artifact shapes.
- `web/src/api/sse.ts`: authenticated incremental SSE parser and reconnect cursor.
- `web/src/sessions/`: loading, deterministic selection, paging, archive/restore, and attention refresh.
- `web/src/workbench/`: pane layout, timeline rendering, composer, current-run rail, and responsive behavior.
- `web/src/runs/`: run reconciliation, cancellation, event following, and error states.
- `web/e2e/`: fake-service browser flows for resume, submit, reconnect, and cancel.

### Task 1: Safe Bounded Timeline Projection

**Files:**
- Create: `src/service/timeline.py`
- Create: `tests/unit/service/test_timeline.py`
- Modify: `src/service/serialization.py`
- Modify: `src/service/facade.py`
- Modify: `src/service/api.py`
- Modify: `src/service/composition.py`
- Modify: `tests/integration/test_service_api.py`

**Interfaces:**
- Consumes: `ConversationReader.read_page(session_id: SessionId, before_sequence: int | None, limit: int) -> Awaitable[ConversationPage]`
- Produces: `timeline_interaction_view(interaction: ConversationInteraction) -> dict[str, JsonValue]`
- Produces: `timeline_page_view(page: ConversationPage) -> dict[str, JsonValue]`
- Produces: `LocalAgentService.read_timeline(session_id: str, *, before_sequence: int | None, limit: int) -> ConversationPage`
- Produces: `GET /v1/sessions/{session_id}/timeline?limit=<n>&before=<sequence>`

- [ ] **Step 1: Write failing projection unit tests**

Cover a user message, assistant text, assistant tool batch with inline success, externalized summary/artifact IDs, denied call, and failed call. Assert only `sequence_from`, `sequence_through`, `kind`, safe text, tool name, tool call ID, bounded status/summary, and artifact IDs are returned. Assert raw arguments, inline result bodies, failure detail, environment fields, and patch text are absent from serialized JSON.

- [ ] **Step 2: Add failing pagination and ownership API tests**

Build more interactions than `max_list_items`; request newest and older pages; assert newest-first API pages, interaction-aligned cursor, no duplicates, and complete tool batches. Assert archived sessions remain readable after restore rules, foreign-profile sessions return `404`, malformed/zero/oversized cursor or limit returns `400`, and the journal reader receives the bounded limit exactly once.

- [ ] **Step 3: Run focused tests and verify failure**

Run: `uv run --locked python -m pytest tests/unit/service/test_timeline.py tests/integration/test_service_api.py -q`

Expected: FAIL because timeline projection and endpoint do not exist.

- [ ] **Step 4: Implement safe projection and service access**

Inject a `ConversationReader` into `LocalAgentService` separately from the `RunJournal` protocol and pass the SQLite journal from `create_local_service()`. Verify ownership with `_owned()` before reading. For tool batches, parse only the durable envelope, map tool names and stable statuses through explicit allowlists, keep externalized summaries bounded, and discard inline result values and failure details.

- [ ] **Step 5: Implement timeline API pagination**

Return `{ "interactions": [...], "next_before_sequence": int | null }`. Use numeric exclusive cursors, the configured list maximum, and `Cache-Control: no-store`. Preserve the existing reader's newest-first ordering; the frontend reverses a page only for visual chronological display.

- [ ] **Step 6: Run focused tests**

Run: `uv run --locked python -m pytest tests/unit/service/test_timeline.py tests/integration/test_service_api.py -q`

Expected: PASS.

- [ ] **Step 7: Commit**

```powershell
git add src/service/timeline.py src/service/serialization.py src/service/facade.py src/service/api.py src/service/composition.py tests/unit/service/test_timeline.py tests/integration/test_service_api.py
git commit -m "feat(service): expose bounded conversation timeline"
```

### Task 2: Typed Session State and Deterministic Selection

**Files:**
- Create: `web/src/api/types.ts`
- Create: `web/src/sessions/sessionSelection.ts`
- Create: `web/src/sessions/sessionSelection.test.ts`
- Create: `web/src/sessions/useSessions.ts`
- Create: `web/src/sessions/useSessions.test.tsx`
- Modify: `web/src/api/client.ts`
- Modify: `web/src/app/App.tsx`

**Interfaces:**
- Consumes: `GET /v1/sessions`, `GET /v1/tasks`, `GET /v1/sessions/{session_id}/run`, timeline API from Task 1
- Produces: `selectInitialSession(sessions: SessionView[], tasks: TaskView[], rememberedId: string | null) -> string | null`
- Produces: `useSessions(client: ApiClient) -> SessionController`
- Produces: typed `SessionView`, `TaskView`, `RunView`, `TimelinePage`, `TimelineInteraction`

- [ ] **Step 1: Write failing selection-order tests**

Assert exact priority: newest `waiting_approval`, newest non-terminal, valid remembered non-archived session, newest non-archived, then `null`. Add cases for missing/archived remembered IDs, equal timestamps with stable session-ID tie break, empty task pages, malformed server timestamps, and concurrent task refresh.

- [ ] **Step 2: Write failing hook tests**

Assert the controller loads sessions and tasks once, selects deterministically, stores only the selected ID and pane preferences in `localStorage`, never stores messages or credentials, and cancels stale detail requests when selection changes.

- [ ] **Step 3: Run frontend tests and verify failure**

Run: `npm --prefix web test -- --run src/sessions`

Expected: FAIL because the modules do not exist.

- [ ] **Step 4: Implement strict response types and selection**

Extend runtime decoders for every consumed response. Keep selection as a pure function. The hook owns pagination and request cancellation but does not own run transitions.

- [ ] **Step 5: Render authenticated empty/loading/recovery states in `App`**

After bootstrap, show loading, no-session creation prompt, or the selected workbench route. Do not create a session automatically; the user action remains explicit.

- [ ] **Step 6: Run frontend tests and checks**

Run: `npm --prefix web test -- --run src/sessions && npm --prefix web run typecheck`

Expected: PASS.

- [ ] **Step 7: Commit**

```powershell
git add web/src/api web/src/sessions web/src/app/App.tsx
git commit -m "feat(web): select and restore local sessions"
```

### Task 3: Conversation Workbench Layout and History

**Files:**
- Create: `web/src/workbench/Workbench.tsx`
- Create: `web/src/workbench/Workbench.test.tsx`
- Create: `web/src/workbench/SessionPane.tsx`
- Create: `web/src/workbench/ConversationPane.tsx`
- Create: `web/src/workbench/RunContextPane.tsx`
- Create: `web/src/workbench/workbench.css`
- Create: `web/src/sessions/useTimeline.ts`
- Create: `web/src/sessions/useTimeline.test.tsx`
- Modify: `web/src/app/App.tsx`

**Interfaces:**
- Consumes: Task 2 `SessionController`, Task 1 timeline API
- Produces: `Workbench({ client, sessions, selectedSessionId }: WorkbenchProps) -> JSX.Element`
- Produces: `useTimeline(client: ApiClient, sessionId: string) -> TimelineController`

- [ ] **Step 1: Write failing timeline and pane tests**

Assert newest page is rendered chronologically, loading older pages prepends without scroll jump, interaction keys use sequence ranges, raw HTML is never injected, and assistant/user/tool-batch interactions use distinct semantic markup. Assert left and right panes have accessible labels, resize bounds, keyboard-operable collapse, and saved presentation preferences only.

- [ ] **Step 2: Run workbench tests and verify failure**

Run: `npm --prefix web test -- --run src/workbench src/sessions/useTimeline.test.tsx`

Expected: FAIL because workbench components do not exist.

- [ ] **Step 3: Implement the selected A layout**

Use CSS grid with bounded left/right tracks, a readable center line length, and a sticky composer location. On narrow windows, convert the left pane to a drawer and the right pane to an explicit details sheet; never hide a pending-approval badge.

- [ ] **Step 4: Implement bounded timeline pagination**

Keep server pages newest-first in state and derive a chronological render list. Preserve scroll anchor when older content is inserted. Abort in-flight pages on session change and reject cursor loops or malformed sequence overlap.

- [ ] **Step 5: Apply the approved visual tokens**

Use the exact palette and font roles from the spec, semantic status colors, visible keyboard focus, `prefers-reduced-motion`, and no external fonts or assets. Avoid equal-card dashboard styling; approvals, artifacts, and failures are the only card-like objects.

- [ ] **Step 6: Run component, accessibility, and type checks**

Run: `npm --prefix web test -- --run src/workbench src/sessions && npm --prefix web run typecheck && npm --prefix web run lint`

Expected: PASS.

- [ ] **Step 7: Commit**

```powershell
git add web/src/workbench web/src/sessions web/src/app/App.tsx
git commit -m "feat(web): add conversation workbench"
```

### Task 4: Submission, Authenticated SSE, Reconciliation, and Cancellation

**Files:**
- Create: `web/src/api/sse.ts`
- Create: `web/src/api/sse.test.ts`
- Create: `web/src/runs/runController.ts`
- Create: `web/src/runs/runController.test.ts`
- Create: `web/src/runs/useCurrentRun.ts`
- Create: `web/src/runs/useCurrentRun.test.tsx`
- Modify: `web/src/workbench/ConversationPane.tsx`
- Modify: `web/src/workbench/RunContextPane.tsx`
- Create: `web/e2e/conversation.spec.ts`

**Interfaces:**
- Consumes: message, Run, cancel, and SSE endpoints
- Produces: `parseSseStream(stream: ReadableStream<Uint8Array>, onEvent: (event: RunEvent) -> void) -> Promise<string | null>`
- Produces: `followRun(client: ApiClient, identity: RunIdentity, cursor: string | null, signal: AbortSignal) -> Promise<RunView>`
- Produces: `RunController.submit(message: string)`, `RunController.cancel()`, `RunController.refresh()`

- [ ] **Step 1: Write failing SSE parser tests**

Cover UTF-8 split across chunks, CRLF and LF frames, multiline `data`, comments, blank frames, unknown fields, bounded event size, duplicate IDs, cursor advancement only after a completely decoded event, premature EOF, `401`, and absolute-token-expiry stream completion.

- [ ] **Step 2: Write failing run-controller tests**

Assert every submit uses a stable UUID submission ID, disables only the active composer mutation, never automatically retries POST/approval/cancel, reconnects GET streaming with the last delivered cursor, and always refreshes the Run projection after EOF, reconnect, mutation response, `409`, or ambiguous network failure.

- [ ] **Step 3: Run tests and verify failure**

Run: `npm --prefix web test -- --run src/api/sse.test.ts src/runs`

Expected: FAIL because the parser and controller do not exist.

- [ ] **Step 4: Implement the bounded SSE parser and run controller**

Use authenticated `fetch()` with `Accept: text/event-stream`, `Last-Event-ID`, and `cache: no-store`. Back off bounded reconnect attempts only for GET streaming. All mutations reconcile through authoritative GET and surface a user action when outcome remains unknown.

- [ ] **Step 5: Wire composer and current-run rail**

Render committed user input after acceptance, neutral `working` state for non-terminal runs, cancellation as an explicit action, terminal text only from Run/timeline projections, and stable error-code recovery copy. Do not show a typing animation or transport fragments.

- [ ] **Step 6: Add browser flow for resume, submit, interrupt, reconcile, and cancel**

The fake service must commit an event before dropping the first stream. Assert the browser reconnects with the cursor, fetches the final Run once, and never repeats the message POST. Add a concurrent `409` case and a cancellation case.

- [ ] **Step 7: Run frontend and browser tests**

Run: `npm --prefix web test -- --run && npm --prefix web run e2e -- conversation.spec.ts`

Expected: PASS.

- [ ] **Step 8: Commit**

```powershell
git add web/src/api/sse.ts web/src/api/sse.test.ts web/src/runs web/src/workbench web/e2e/conversation.spec.ts
git commit -m "feat(web): follow durable agent runs"
```

### Task 5: Cross-session Attention and Workbench Hardening

**Files:**
- Create: `web/src/sessions/useAttentionRefresh.ts`
- Create: `web/src/sessions/useAttentionRefresh.test.tsx`
- Modify: `web/src/workbench/SessionPane.tsx`
- Modify: `web/src/workbench/RunContextPane.tsx`
- Modify: `web/src/workbench/workbench.css`
- Modify: `web/e2e/conversation.spec.ts`

**Interfaces:**
- Consumes: bounded `GET /v1/tasks` refresh and Task 2 session controller
- Produces: `useAttentionRefresh(client: ApiClient, intervalMs: number = 15_000) -> AttentionState`

- [ ] **Step 1: Write failing attention tests**

Assert refresh on window focus and every 15 seconds while visible, pause while hidden/offline, one request in flight, bounded pagination, and cleanup on unmount. When another session becomes `waiting_approval`, assert a persistent badge and accessible announcement appear without changing selected session, composer focus, or scroll position.

- [ ] **Step 2: Run focused tests and verify failure**

Run: `npm --prefix web test -- --run src/sessions/useAttentionRefresh.test.tsx src/workbench`

Expected: FAIL because attention refresh does not exist.

- [ ] **Step 3: Implement attention refresh and non-forced navigation**

Use Page Visibility and online/focus events. Dedupe task identities, retain attention until authoritative refresh clears it, and let the user switch through the session badge.

- [ ] **Step 4: Add responsive, keyboard, and reduced-motion browser assertions**

Exercise desktop and narrow viewports, pane collapse/restore, tab order, focus retention after timeline updates, status semantics without color, and reduced-motion media emulation.

- [ ] **Step 5: Run complete workbench verification**

Run:

```powershell
npm --prefix web test -- --run
npm --prefix web run typecheck
npm --prefix web run lint
npm --prefix web run build
npm --prefix web run e2e -- conversation.spec.ts
uv run --locked ruff check .
uv run --locked mypy src
uv run --locked python -m pytest
```

Expected: every command exits 0 with zero test failures.

- [ ] **Step 6: Commit**

```powershell
git add web/src/sessions web/src/workbench web/e2e/conversation.spec.ts
git commit -m "feat(web): surface cross-session attention"
```

## Workbench Completion Gate

- [ ] A user can create, select, archive, restore, and resume sessions from the workbench.
- [ ] History pagination remains bounded and tool batches remain indivisible.
- [ ] Message submission, stream interruption, refresh, service restart, and cancellation reconcile without repeated side effects.
- [ ] A waiting approval in another session is visible without stealing navigation or focus.
- [ ] Desktop and narrow-window keyboard flows pass browser tests.
- [ ] Request a whole-slice review focused on transcript redaction, cursor correctness, mutation ambiguity, and cross-tab concurrency before starting the controls plan.
