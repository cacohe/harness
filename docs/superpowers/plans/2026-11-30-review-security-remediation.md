# Review Security Remediation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close every actionable security review thread on PR #26 without weakening the personal agent's fail-closed permission boundary.

**Architecture:** Canonical workspace paths are checked against the caller spelling before ignore and sensitive-name authorization. Remembered command rules retain the human-readable executable family but match a deterministic SHA-256 digest of the complete canonical argv, so raw arguments and secrets never enter `control.db`. Approval remains authoritative before remembered permissions are persisted, and post-effect audit failure is reported separately without falsifying the tool result.

**Tech Stack:** Python 3.11, asyncio, FastAPI, SQLite, pytest, Typer

**Spec:** `docs/superpowers/specs/2026-11-28-personal-agent-design.md`

## Global Constraints

- Path tools resolve real paths before authorization and never expose configured sensitive paths.
- A deny always overrides an allow; malformed or ambiguous policy data fails closed.
- Credentials, raw environment values, file contents, command output, and full tool arguments are never persisted in rules or audit rows.
- Commands execute only as native argv without a shell and remain workspace-scoped.
- Existing version 1-3 control databases migrate forward without losing sessions, archive state, rules, or audit history.
- Every production fix follows a witnessed RED→GREEN regression test.

## Review Focus

- Windows trailing-dot, trailing-space, case-only, and 8.3 aliases must not bypass sensitive or ignored path checks; Task 1 covers these inputs.
- Repository, global, and system Git configuration must not cause `git_status` to invoke user-controlled programs; Task 2 covers configuration isolation.
- Two commands with the same executable but different argv must not share remembered authority; Task 3 covers exact digest matching and migration.
- A failed or conflicting approval must not leave an effective remembered permission; Task 4 covers ordering and failure paths.
- A successful non-idempotent tool result must remain successful when only outcome audit persistence fails; Task 5 covers this failure mode.

---

### Task 1: Canonical Workspace Authorization

**Files:**
- Modify: `src/adapters/tools/workspace_paths.py`
- Test: `tests/unit/adapters/tools/test_workspace_paths.py`

**Interfaces:**
- Consumes: `WorkspacePaths.resolve(relative: str, *, for_write: bool = False) -> Path`
- Produces: canonical-spelling validation shared by reads and writes before visibility checks

- [ ] Add failing tests for trailing-dot/space aliases, ignored-file aliases, Windows 8.3 aliases when available, and allowed case-only spelling.
- [ ] Run the focused tests and verify they fail because aliases reach the canonical target.
- [ ] Compare normalized requested parts with resolved real relative parts using platform text identity, reject lossy aliases, and conservatively reject Windows-trimmed suffixes.
- [ ] Run `uv run pytest tests/unit/adapters/tools/test_workspace_paths.py -q` and expect PASS.
- [ ] Commit as `fix(paths): authorize canonical workspace spelling`.

### Task 2: Hermetic Git Status

**Files:**
- Modify: `src/adapters/tools/workspace.py`
- Modify: `src/adapters/tools/command.py`
- Test: `tests/unit/adapters/tools/test_workspace.py`
- Test: `tests/unit/adapters/tools/test_command.py`

**Interfaces:**
- Consumes: `RunCommandTool.__call__(arguments) -> dict[str, object]`
- Produces: a fixed Git status argv/environment that ignores global/system configuration and executable extension points

- [ ] Add failing tests that capture the Git argv/environment and prove unsafe inherited configuration is not available.
- [ ] Run the focused tests and verify the hermetic flags/environment are absent.
- [ ] Disable system/global config and pager/prompt behavior, override fsmonitor/hooks/external diff/submodule recursion, and retain bounded porcelain parsing.
- [ ] Run `uv run pytest tests/unit/adapters/tools/test_workspace.py tests/unit/adapters/tools/test_command.py -q` and expect PASS.
- [ ] Commit as `fix(tools): isolate git status configuration`.

### Task 3: Exact Remembered Command Matching

**Files:**
- Modify: `src/service/permissions.py`
- Modify: `src/service/control_store.py`
- Modify: `src/service/serialization.py`
- Modify: `src/cli/main.py`
- Modify: `docs/local-agent.md`
- Test: `tests/unit/service/test_permissions.py`
- Test: `tests/unit/service/test_control_store.py`
- Test: `tests/unit/service/test_serialization.py`
- Test: `tests/unit/cli/test_client.py`
- Test: `tests/integration/test_service_api.py`

**Interfaces:**
- Produces: `PolicyTarget.command_digest: str | None`, a lowercase SHA-256 digest of canonical JSON for the complete argv
- Produces: control schema v4 with nullable `command_digest` on permission rules; legacy family-only command rules migrate as revoked/non-matching authority
- Preserves: `command_family` as the only command value exposed by list/audit projections

- [ ] Add failing tests showing remembered `git status` does not match `git clean`, argument changes change the digest, raw argv never appears in SQLite/API output, and v3 migrates safely.
- [ ] Run focused policy/store/serialization/API tests and verify family-only matching still incorrectly allows the second argv.
- [ ] Add exact argv digest classification, validation, matching, schema v4 migration, and safe legacy handling.
- [ ] Update CLI/help/docs to state that remembered command authority is bound to the exact argv while stored projections remain redacted.
- [ ] Run the focused unit and integration tests and expect PASS.
- [ ] Commit as `fix(permissions): bind command rules to exact argv`.

### Task 4: Persist Memory Only After Approval

**Files:**
- Modify: `src/service/permissions.py`
- Modify: `src/service/facade.py`
- Modify: `src/service/api.py`
- Test: `tests/integration/test_service_api.py`
- Test: `tests/unit/service/test_permissions.py`

**Interfaces:**
- Produces: a side-effect-free permission-rule builder used before approval and persistence only after `service.decide(...)` succeeds
- Preserves: the standalone `/v1/permissions` endpoint's explicit rule-creation behavior

- [ ] Add failing tests for approval conflict/failure leaving no active remembered rule and successful approval persisting one rule.
- [ ] Run focused tests and verify the current pre-approval write leaves authority behind.
- [ ] Split rule construction from persistence, capture the pending binding, commit approval first, and add the remembered rule only on the successful path.
- [ ] Run focused tests and expect PASS.
- [ ] Commit as `fix(service): remember only committed approvals`.

### Task 5: Preserve Completed Tool Results on Audit Failure

**Files:**
- Modify: `src/adapters/tools/policy.py`
- Test: `tests/unit/adapters/tools/test_policy.py`

**Interfaces:**
- Preserves: fail-closed audit before delegate execution
- Produces: best-effort, separately logged outcome audit after delegate completion while returning the immutable real `ToolResult`

- [ ] Add a failing test where dispatch audit succeeds, delegate succeeds, and outcome audit fails; assert the successful result is returned exactly once.
- [ ] Run the test and verify the current gateway returns `FAILED`.
- [ ] Log a bounded audit-storage diagnostic without request arguments and return the captured delegate result.
- [ ] Run `uv run pytest tests/unit/adapters/tools/test_policy.py -q` and expect PASS.
- [ ] Commit as `fix(tools): preserve results after audit failure`.

### Final Verification and Review

- [ ] Run `uv run ruff check .`.
- [ ] Run `uv run mypy src tests` on Windows and `uv run mypy --platform linux src`.
- [ ] Run `uv run pytest` and confirm zero failures.
- [ ] Request one fresh whole-branch code review focused on the five original PR threads.
- [ ] Fix any Critical or Important finding with a witnessed RED→GREEN test, then rerun the full suite.
- [ ] Push the branch, reply to each inline thread with the concrete fix, and confirm PR checks are green.
