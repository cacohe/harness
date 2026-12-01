# Web UI Controls and Hardening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Complete the personal local Web UI with safe approval controls, verified artifact access, secondary administration views, and release-grade security and accessibility checks.

**Architecture:** Extend the existing service projections with explicit browser-safe capabilities instead of reconstructing policy in React. Keep every mutation authenticated, idempotency-aware, and reconciled from authoritative GET state. Fetch artifacts through authenticated same-origin requests, verify their metadata before saving, and keep every list and preview bounded.

**Tech Stack:** Python 3.11, FastAPI, Pydantic, React, TypeScript, Vite, Vitest, Testing Library, Playwright, Ruff, mypy, pytest.

**Spec:** `docs/superpowers/specs/2026-12-01-local-web-ui-design.md`

## Global Constraints

- The browser never receives raw tool arguments, unbounded tool output, hidden failure detail, long-lived keyring credentials, or policy internals.
- Approval choices come from server-projected capabilities; the client must not infer whether session or permanent approval is valid.
- All collections, audit views, previews, and downloads have explicit server or client bounds.
- A `409`, timeout, lost SSE connection, or ambiguous mutation result triggers authoritative refresh; mutations are never automatically replayed.
- Browser artifact saving is limited to 64 MiB and verifies declared byte count and SHA-256 before offering a file.
- Free-form user and assistant text is trusted local content, rendered as text by default, and never interpolated into executable HTML.
- Preserve CLI behavior and wire compatibility unless a task explicitly extends a response with additive fields.

## Review Focus

1. **Approval scope escalation:** the UI must render only scopes explicitly authorized by the service.
2. **Sensitive projection leakage:** no raw arguments, inline tool results, secrets, or internal failure detail may enter browser JSON or logs.
3. **Artifact integrity and memory bounds:** reject oversized, truncated, or digest-mismatched content before save.
4. **Mutation ambiguity:** every conflict or interrupted request must converge via GET without duplicate side effects.
5. **Release regressions:** browser auth, CSP, keyboard navigation, reduced motion, packaging, and existing CLI tests must remain intact.

## File Structure

- Modify `src/service/serialization.py` for approval capabilities and bounded secondary projections.
- Modify `src/service/facade.py` and `src/service/api.py` for bounded task, audit, permission, and artifact metadata contracts.
- Modify `tests/unit/service/test_serialization.py` and `tests/integration/test_service_api.py` for projection and authorization coverage.
- Create `web/src/approvals/` for approval state, components, and tests.
- Create `web/src/artifacts/` for preview, integrity verification, save flow, and tests.
- Create `web/src/admin/` for archived sessions, tasks, permissions, audit, and health views.
- Modify `web/src/workbench/` to connect the controls to the approved three-pane shell.
- Create `web/e2e/controls.spec.ts` and `web/e2e/security.spec.ts` for complete browser journeys.
- Modify `src/service/static.py`, packaging metadata, CI, and `docs/local-agent.md` for release hardening.

### Task 1: Server-projected Approval Capabilities

**Files:**
- Modify: `src/service/serialization.py`
- Modify: `src/service/facade.py`
- Modify: `src/service/api.py`
- Modify: `tests/unit/service/test_serialization.py`
- Modify: `tests/integration/test_service_api.py`

**Interfaces:**
- Produces: `approval_capability_view(pending_approval, policy) -> dict[str, object]`
- Adds: `approval.capabilities: { allow_once: bool, allow_session: bool, allow_always: bool, deny: bool }`
- Preserves: existing safe `approval_preview` fields and approval mutation endpoints

- [ ] **Step 1: Write failing projection tests**

Cover commands and patches that allow different remembered scopes. Assert the response includes only boolean capabilities and safe preview fields, and contains no raw arguments, command text, patch body, policy rule, or secret-bearing environment values.

- [ ] **Step 2: Write failing API authorization tests**

Request each approval scope through the API. Assert unsupported scopes fail closed, stale versions return `409`, and the response can be refreshed to the current pending or terminal state without repeating the mutation.

- [ ] **Step 3: Run the focused tests and verify failure**

Run: `uv run --locked python -m pytest tests/unit/service/test_serialization.py tests/integration/test_service_api.py -q`

Expected: FAIL because approval capabilities are not projected.

- [ ] **Step 4: Implement the smallest safe projection**

Derive capabilities beside the authoritative policy decision in the service layer. Serialize booleans and bounded safe preview data only. Validate requested scope again during mutation; never trust the client-rendered capability.

- [ ] **Step 5: Run tests and commit**

Run the focused command from Step 3; expect PASS.

```powershell
git add src/service/serialization.py src/service/facade.py src/service/api.py tests/unit/service/test_serialization.py tests/integration/test_service_api.py
git commit -m "feat(service): project safe approval capabilities"
```

### Task 2: Approval Controls in the Workbench

**Files:**
- Create: `web/src/approvals/types.ts`
- Create: `web/src/approvals/ApprovalCard.tsx`
- Create: `web/src/approvals/ApprovalPanel.tsx`
- Create: `web/src/approvals/useApproval.ts`
- Create: `web/src/approvals/ApprovalCard.test.tsx`
- Create: `web/src/approvals/useApproval.test.ts`
- Modify: `web/src/api/types.ts`
- Modify: `web/src/workbench/ConversationPane.tsx`
- Modify: `web/src/workbench/RunContextPane.tsx`
- Create: `web/e2e/controls.spec.ts`

**Interfaces:**
- Produces: `ApprovalCapabilities` matching the server booleans exactly
- Produces: `useApproval(sessionId, runId)` with `approve(scope)`, `deny()`, `pending`, and `error`
- Consumes: authoritative run refresh and selection behavior from the workbench plan

- [ ] **Step 1: Write failing component and hook tests**

Assert approval appears inline at the related tool event and in the right pane, unsupported scope buttons do not render, destructive actions require an explicit click, pending requests disable all approval controls, and keyboard focus returns to the updated run state.

- [ ] **Step 2: Add failing conflict and ambiguity tests**

Simulate `409`, network loss after the server commits, and double click. Assert the hook sends at most one in-flight mutation and refreshes the run before allowing another decision.

- [ ] **Step 3: Run tests and verify failure**

Run: `npm --prefix web test -- --run web/src/approvals`

Expected: FAIL because approval controls do not exist.

- [ ] **Step 4: Implement controls from server capabilities**

Render concise safe previews, semantic buttons for approve once/session/always and deny, and a non-color-only status. Do not reconstruct tool arguments or policy rules in the browser.

- [ ] **Step 5: Add the browser journey**

Cover approve once, remembered approval when offered, denial, stale approval conflict, and approval waiting in another session without forced navigation.

- [ ] **Step 6: Verify and commit**

Run:

```powershell
npm --prefix web test -- --run web/src/approvals
npm --prefix web run e2e -- controls.spec.ts
```

Expected: both commands exit 0.

```powershell
git add web/src/approvals web/src/api/types.ts web/src/workbench/ConversationPane.tsx web/src/workbench/RunContextPane.tsx web/e2e/controls.spec.ts
git commit -m "feat(web): add safe approval controls"
```

### Task 3: Bounded Artifact Preview and Verified Save

**Files:**
- Create: `web/src/artifacts/types.ts`
- Create: `web/src/artifacts/integrity.ts`
- Create: `web/src/artifacts/artifactClient.ts`
- Create: `web/src/artifacts/ArtifactPreview.tsx`
- Create: `web/src/artifacts/integrity.test.ts`
- Create: `web/src/artifacts/ArtifactPreview.test.tsx`
- Modify: `web/src/workbench/ConversationPane.tsx`
- Modify: `web/e2e/controls.spec.ts`
- Modify: `tests/integration/test_service_api.py`

**Interfaces:**
- Produces: `MAX_BROWSER_ARTIFACT_BYTES = 64 * 1024 * 1024`
- Produces: `verifyArtifact(bytes, expectedSize, expectedSha256) -> Promise<void>`
- Produces: `fetchArtifact(id, signal) -> Promise<VerifiedArtifact>`
- Consumes: authenticated artifact metadata and content endpoints

- [ ] **Step 1: Write failing integrity tests**

Cover valid content, byte-count mismatch, SHA-256 mismatch, declared size above 64 MiB, streamed bytes crossing the limit, cancellation, and filenames containing path separators.

- [ ] **Step 2: Add failing component and service tests**

Assert bounded UTF-8 text preview, binary metadata-only display, authenticated fetch, safe filename handling, and an exact CLI fallback command for oversized content. Confirm unauthorized and missing artifacts reveal no filesystem path.

- [ ] **Step 3: Run focused tests and verify failure**

Run:

```powershell
npm --prefix web test -- --run web/src/artifacts
uv run --locked python -m pytest tests/integration/test_service_api.py -q
```

Expected: frontend tests FAIL because the artifact client is absent; backend tests document the existing safe contract or expose gaps to fix minimally.

- [ ] **Step 4: Implement bounded streaming, verification, and save**

Check declared size before download, count bytes while reading, abort above the limit, hash the final bytes with Web Crypto, and only then create a temporary object URL. Revoke it after save. Render text with normal React text nodes, never `dangerouslySetInnerHTML`.

- [ ] **Step 5: Verify and commit**

Run both focused commands from Step 3 plus `npm --prefix web run e2e -- controls.spec.ts`; expect PASS.

```powershell
git add web/src/artifacts web/src/workbench/ConversationPane.tsx web/e2e/controls.spec.ts tests/integration/test_service_api.py
git commit -m "feat(web): verify artifacts before browser save"
```

### Task 4: Bounded Secondary Administration Views

**Files:**
- Create: `web/src/admin/AdminRouter.tsx`
- Create: `web/src/admin/ArchivedSessionsView.tsx`
- Create: `web/src/admin/TasksView.tsx`
- Create: `web/src/admin/PermissionsView.tsx`
- Create: `web/src/admin/AuditView.tsx`
- Create: `web/src/admin/HealthView.tsx`
- Create: `web/src/admin/AdminRouter.test.tsx`
- Create: `web/src/admin/adminViews.test.tsx`
- Modify: `web/src/App.tsx`
- Modify: `web/src/api/types.ts`
- Modify: `src/service/serialization.py`
- Modify: `src/service/api.py`
- Modify: `tests/integration/test_service_api.py`

**Interfaces:**
- Produces: internal routes for workbench, archived sessions, tasks, permissions, audit, and health
- Consumes: cursor-bounded service endpoints; no view requests an unbounded collection
- Preserves: archive/restore and permission revoke semantics from existing APIs

- [ ] **Step 1: Write failing routing and view tests**

Assert direct navigation, back/forward behavior, selected-session preservation, loading/empty/error states, keyboard landmarks, and cursor pagination. Test archive/restore and permission revoke with confirmation and authoritative refresh.

- [ ] **Step 2: Add API bound and redaction tests**

For every secondary endpoint, assert maximum page size, stable cursor behavior, safe unknown-cursor failure, and absence of credentials, raw tool arguments, artifact paths, and internal exception detail.

- [ ] **Step 3: Run focused tests and verify failure**

Run:

```powershell
npm --prefix web test -- --run web/src/admin
uv run --locked python -m pytest tests/integration/test_service_api.py -q
```

Expected: FAIL because secondary views and any missing bounds are not implemented.

- [ ] **Step 4: Implement the smallest navigable views**

Use semantic navigation and compact tables/lists. Keep the workbench primary; secondary screens expose only actions already supported by the local service. Refresh after mutations and never optimistic-delete authoritative records.

- [ ] **Step 5: Verify and commit**

Run the focused commands from Step 3; expect PASS.

```powershell
git add web/src/admin web/src/App.tsx web/src/api/types.ts src/service/serialization.py src/service/api.py tests/integration/test_service_api.py
git commit -m "feat(web): add local administration views"
```

### Task 5: Security, Accessibility, Packaging, and Release Gate

**Files:**
- Create: `web/e2e/security.spec.ts`
- Modify: `web/e2e/controls.spec.ts`
- Modify: `src/service/static.py`
- Modify: `tests/integration/test_service_api.py`
- Modify: `pyproject.toml`
- Modify: `.github/workflows/ci.yml`
- Modify: `docs/local-agent.md`

**Interfaces:**
- Produces: restrictive CSP and security headers for same-origin packaged assets
- Produces: documented `harness web` start, expiry, revoke, recovery, and CLI fallback workflow
- Preserves: wheel/sdist inclusion of built frontend assets

- [ ] **Step 1: Write failing security and accessibility journeys**

Cover bootstrap grant replay, foreign/missing `Origin`, browser-token expiry and revoke, CSP without inline-script exceptions, HTML-like message text, refresh recovery, two tabs, keyboard-only approval, reduced motion, narrow viewport, and accessible names/status announcements.

- [ ] **Step 2: Add packaging and documentation assertions**

Build a wheel in a clean temporary directory, inspect its file list, install it into an isolated environment, and verify `harness web` can serve the hashed frontend entry point. Document that the service must already be running and that artifacts above 64 MiB use the displayed CLI command.

- [ ] **Step 3: Run targeted tests and verify failure**

Run:

```powershell
npm --prefix web run e2e -- security.spec.ts controls.spec.ts
uv run --locked python -m pytest tests/integration/test_service_api.py -q
```

Expected: at least one new security, accessibility, or packaging assertion fails before hardening.

- [ ] **Step 4: Apply minimal hardening**

Add only the headers, focus behavior, recovery handling, package data, and documentation required by the failing tests. Keep CSP compatible with hashed static assets and prohibit inline executable content.

- [ ] **Step 5: Run the complete release gate**

Run:

```powershell
npm --prefix web test -- --run
npm --prefix web run typecheck
npm --prefix web run lint
npm --prefix web run build
npm --prefix web run e2e
uv run --locked ruff check .
uv run --locked mypy src
uv run --locked python -m pytest
uv run --locked python -m build
```

Expected: every command exits 0, the wheel contains the built Web UI, and no test needs network access.

- [ ] **Step 6: Review and commit**

Request a whole-slice review against the five Review Focus items, fix findings, rerun Step 5, then commit:

```powershell
git add web/e2e src/service/static.py tests/integration/test_service_api.py pyproject.toml .github/workflows/ci.yml docs/local-agent.md
git commit -m "test(web): harden local UI release"
```

## Controls and Hardening Completion Gate

- [ ] The service, not React, determines every available approval scope.
- [ ] Approval conflicts and ambiguous mutations reconcile without duplicate side effects.
- [ ] Browser artifact saving rejects content above 64 MiB and all size or SHA-256 mismatches.
- [ ] Archived sessions, tasks, permissions, audit, and health remain bounded and redact sensitive internals.
- [ ] Browser authentication expiry, revocation, Origin checks, CSP, and bootstrap replay protections pass end-to-end tests.
- [ ] Keyboard, reduced-motion, narrow-window, packaging, CLI compatibility, and the complete Python/TypeScript suites pass.
