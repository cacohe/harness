# Persistent Permissions and Local Tools Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add explainable persistent permission rules, redacted audit records, and bounded workspace file, search, patch, Git-status, and native command tools to the local personal agent.

**Architecture:** A Core `ToolPolicy` port freezes an allow/ask/deny decision into each durable tool request before execution state is committed. A service policy engine classifies normalized operations against profile/session rules stored in `control.db`; a gateway wrapper revalidates policy immediately before dispatch and appends the outcome. Built-in adapters operate only in explicitly configured workspaces, never invoke a shell, and retain the existing claim-before-effect tool execution boundary.

**Tech Stack:** Python 3.11+, SQLite, pathlib/os/subprocess, pathspec, FastAPI, Typer, pytest, mypy, Ruff.

**Spec:** `docs/superpowers/specs/2026-11-28-personal-agent-design.md`

## Global Constraints

- The model cannot create, modify, or revoke permission rules.
- A deny always overrides an allow; unclassified or malformed mutating operations ask or deny, never silently allow.
- Paths are normalized and checked against an explicitly configured workspace before any read or side effect; links/reparse points cannot escape it.
- Commands use an argv array with `shell=False`, a workspace-relative cwd, bounded elapsed time and bounded stdout/stderr.
- Credentials, raw environment values, file contents, command output, and full tool arguments are never persisted in rules or audit rows.
- Rule evaluation is frozen into the durable tool call, then revalidated immediately before execution so a tightened live policy fails closed.
- Existing tool claim-before-effect idempotency, run-journal atomicity, and Artifact ownership remain unchanged.
- Policy and audit data live in `control.db`; credentials remain in the operating-system credential provider or process environment.
- Existing configurations without a workspace remain valid and expose no workspace tools.
- Web tools, MCP management, model routing, memory, recurring scheduling, and the Web UI remain out of scope.

## Review Focus

- A path containing `..`, a symlink, junction/reparse point, case variation, or a replaced parent must not escape its workspace; pin in Tasks 3 and 4.
- A persisted allow must not override a newer matching deny, and a revoked rule must stop a waiting call before its side effect; pin in Tasks 2 and 5.
- A command containing shell metacharacters must remain one literal argv value and never be interpreted by a shell; pin in Task 4.
- Cancellation or timeout must terminate the process tree and must not publish a successful execution claim; pin in Task 4.
- Corrupt policy rows, malformed tool JSON, and audit write failure must fail closed without leaking arguments, paths, or secrets; pin in Tasks 2 and 5.

---

## Planned File Structure

```text
src/core/tools/policy.py                 pure policy port and decision values
src/service/permissions.py               classification, matching, redaction, service API
src/service/control_store.py             schema v3 rule and audit persistence
src/adapters/tools/workspace_paths.py    workspace containment and ignore handling
src/adapters/tools/workspace.py          read/list/search/patch/Git status entries
src/adapters/tools/command.py            native bounded command entry
src/adapters/tools/policy.py             execution-time revalidation/audit gateway
src/service/composition.py               built-in catalog and policy wiring
src/service/api.py                       permission and audit resources
src/cli/client.py                        typed permission API client
src/cli/main.py                          permission/audit commands and remembered approval
```

## Task 1: Durable Policy Decision Port

**Files:**
- Create: `src/core/tools/policy.py`
- Modify: `src/core/execution/coordinator.py`
- Modify: `src/application/composition.py`
- Test: `tests/unit/core/test_run_coordinator.py`
- Test: `tests/unit/application/test_agent_v3.py`

**Interfaces:**
- Produces: `PolicyEffect`, `ToolPolicyInput`, `ToolPolicyDecision`, and async `ToolPolicy.decide(input) -> ToolPolicyDecision`.
- Produces: optional `tool_policy: ToolPolicy | None` composition dependency; `None` preserves current `ToolSpec.requires_approval` behavior.

- [ ] **Step 1: Write failing coordinator tests**

  Add tests proving an `allow` decision freezes `requires_approval=False`, `ask` freezes it to `True`, and `deny` persists an unavailable call without dispatch. Prove policy receives typed profile/session IDs plus the exact immutable tool name, arguments, approval scope, and workspace ID. Test invalid policy responses fail the run before a tool starts.

- [ ] **Step 2: Verify RED**

  Run: `python -m pytest tests/unit/core/test_run_coordinator.py tests/unit/application/test_agent_v3.py -q`

  Expected: FAIL because `src.core.tools.policy` and the composition parameter do not exist.

- [ ] **Step 3: Implement the policy port and coordinator binding**

  Evaluate each available model tool call after schema projection and before `FinishModelCall`. Snapshot every returned decision. `deny` sets `available=False`; `ask` and `allow` only alter the frozen approval requirement. Keep unknown tools unavailable without consulting policy.

- [ ] **Step 4: Verify GREEN and commit**

  Run: `python -m pytest tests/unit/core/test_run_coordinator.py tests/unit/application/test_agent_v3.py -q`

  Expected: PASS.

  Commit: `feat(core): add durable tool policy decisions`

## Task 2: Rule and Audit Persistence

**Files:**
- Modify: `src/service/control_store.py`
- Create: `src/service/permissions.py`
- Test: `tests/unit/service/test_permissions.py`
- Modify: `tests/unit/service/test_control_store.py`

**Interfaces:**
- Consumes: Task 1 policy values.
- Produces: `PermissionRule`, `PermissionAudit`, `PermissionLifetime`, `OperationClass`, `PolicyTarget`, and `PersistentPermissionPolicy`.
- Produces store methods `add_rule`, `list_rules`, `revoke_rule`, `match_rules`, `append_audit`, and `list_audit`, all profile-scoped and cursor-bounded.

- [ ] **Step 1: Write failing schema, matching, and redaction tests**

  Cover migration from user versions 1 and 2 to 3, profile isolation, bounded cursor order, exact/session/profile lifetimes, one-use atomic consumption, deny-over-allow precedence, newest equally specific rule, revocation, malformed rows, and stable opaque rule/audit IDs. Assert audit summaries contain operation class and bounded basenames/command family only, never raw arguments, content, environment values, or absolute paths.

- [ ] **Step 2: Verify RED**

  Run: `python -m pytest tests/unit/service/test_permissions.py tests/unit/service/test_control_store.py -q`

  Expected: FAIL because permission records and schema v3 are absent.

- [ ] **Step 3: Implement schema v3 and the persistent evaluator**

  Store normalized matcher fields rather than arbitrary JSON. Match within one `BEGIN IMMEDIATE` transaction; consume a matching one-use allow at decision time so a crash can only remove permission, never repeat authority. Corrupt or ambiguous matches return `deny` and a safe audit category.

- [ ] **Step 4: Verify GREEN and commit**

  Run: `python -m pytest tests/unit/service/test_permissions.py tests/unit/service/test_control_store.py -q`

  Expected: PASS.

  Commit: `feat(service): persist permission rules and audit`

## Task 3: Workspace Configuration and Safe Paths

**Files:**
- Modify: `src/service/config.py`
- Create: `src/adapters/tools/workspace_paths.py`
- Modify: `harness.example.toml`
- Test: `tests/unit/service/test_config.py`
- Create: `tests/unit/adapters/tools/test_workspace_paths.py`

**Interfaces:**
- Produces: `WorkspaceConfig(workspace_id: str, root: Path)` and `LocalServiceConfig.workspaces: tuple[WorkspaceConfig, ...]`.
- Produces: `WorkspacePaths.resolve(relative, *, for_write=False) -> Path`, `walk(...)`, and `display(path) -> str`.

- [ ] **Step 1: Write failing config and containment tests**

  Cover zero or multiple `[[workspaces]]`, duplicate IDs/roots, relative roots resolved from the TOML file, nonexistent roots, absolute inputs, `..`, symlink/junction escapes, sensitive names, hidden VCS internals, `.gitignore`, `.agentignore`, file-count/depth bounds, Unicode and Windows case normalization. Name the production break for each test: accepting an escaping or ignored target.

- [ ] **Step 2: Verify RED**

  Run: `python -m pytest tests/unit/service/test_config.py tests/unit/adapters/tools/test_workspace_paths.py -q`

  Expected: FAIL because workspace configuration and resolver are absent.

- [ ] **Step 3: Implement immutable workspaces and resolver**

  Add bounded `pathspec` dependency. Never create workspace roots from config. Resolve every existing parent without following an escaping link, revalidate immediately before write publication, and return workspace-relative display values only.

- [ ] **Step 4: Verify GREEN and commit**

  Run: `python -m pytest tests/unit/service/test_config.py tests/unit/adapters/tools/test_workspace_paths.py -q`

  Expected: PASS.

  Commit: `feat(service): configure safe workspaces`

## Task 4: Bounded Built-in Workspace and Command Tools

**Files:**
- Create: `src/adapters/tools/workspace.py`
- Create: `src/adapters/tools/command.py`
- Test: `tests/unit/adapters/tools/test_workspace.py`
- Test: `tests/unit/adapters/tools/test_command.py`

**Interfaces:**
- Consumes: Task 3 `WorkspacePaths`.
- Produces `workspace_entries(workspaces) -> tuple[ToolCatalogEntry, ...]` for `file_read`, `directory_list`, `workspace_search`, `apply_patch`, `git_status`, and `run_command`.
- Every entry uses a stable operation-specific `approval_scope` and the configured `workspace_id`; reads are policy-classified allow candidates, writes and commands are ask candidates.

- [ ] **Step 1: Write failing real-adapter tests**

  Test byte/entry/result bounds, deterministic ordering, binary rejection, ignore behavior, no absolute path disclosure, SHA-256 optimistic concurrency for patches, one-file unified-diff validation, create/update atomic publication, Git porcelain parsing, argv-only execution, literal metacharacters, cwd containment, environment allowlist, output truncation, timeout, cancellation, and Windows process-tree termination. Exercise real files and subprocesses; mock only an OS primitive when reproducing a race or platform failure.

- [ ] **Step 2: Verify RED**

  Run: `python -m pytest tests/unit/adapters/tools/test_workspace.py tests/unit/adapters/tools/test_command.py -q`

  Expected: FAIL because built-in entries do not exist.

- [ ] **Step 3: Implement minimal bounded handlers**

  Parse strict JSON schemas through the existing `LocalToolGateway`. Use `asyncio.create_subprocess_exec(..., shell=False)`, a fresh bounded environment snapshot, and a platform process group/job boundary. Patch exactly one workspace-relative UTF-8 text file per invocation, require the caller's expected preimage hash (or explicit create sentinel), stage beside the target, fsync, revalidate, and atomically replace.

- [ ] **Step 4: Verify GREEN and commit**

  Run: `python -m pytest tests/unit/adapters/tools/test_workspace.py tests/unit/adapters/tools/test_command.py -q`

  Expected: PASS.

  Commit: `feat(tools): add bounded workspace and command tools`

## Task 5: Execution-time Revalidation and Audit

**Files:**
- Create: `src/adapters/tools/policy.py`
- Modify: `src/service/permissions.py`
- Modify: `src/service/composition.py`
- Test: `tests/unit/adapters/tools/test_policy.py`
- Modify: `tests/integration/test_service_composition.py`

**Interfaces:**
- Consumes: Tasks 1-4 policy, store, catalog, and tool entries.
- Produces: `PolicyToolGateway(policy, delegate)` and production wiring that exposes the same catalog to model context and execution.

- [ ] **Step 1: Write failing gateway and composition tests**

  Prove a call allowed when persisted is denied if its matching rule is revoked or superseded before dispatch; no claim or handler runs. Prove the wrapper audits allowed, denied, failed, timed-out, cancelled, and replayed outcomes without raw arguments. Restart the real service and show rules, audit, and tool availability persist.

- [ ] **Step 2: Verify RED**

  Run: `python -m pytest tests/unit/adapters/tools/test_policy.py tests/integration/test_service_composition.py -q`

  Expected: FAIL because execution-time policy wrapping and built-in composition are absent.

- [ ] **Step 3: Implement revalidation and composition**

  Build one catalog per configured workspace, route its specs into `ContextRequest`, route execution through `LocalToolGateway`, and wrap it with `PolicyToolGateway`. Revalidation may tighten an allow to ask/deny but must never loosen the durable approval binding. Treat audit failure as denial before side effects and as a stable diagnostic after a completed idempotent result.

- [ ] **Step 4: Verify GREEN and commit**

  Run: `python -m pytest tests/unit/adapters/tools/test_policy.py tests/integration/test_service_composition.py -q`

  Expected: PASS.

  Commit: `feat(service): enforce live policy around local tools`

## Task 6: Permission API and Remembered Approvals

**Files:**
- Modify: `src/service/facade.py`
- Modify: `src/service/serialization.py`
- Modify: `src/service/api.py`
- Modify: `tests/integration/test_service_api.py`

**Interfaces:**
- Consumes: Task 2 permission service and current pending tool-call ownership checks.
- Produces: `/v1/permissions` list/create/revoke, `/v1/audit`, and optional `remember: "session" | "always"` on approval decisions.

- [ ] **Step 1: Write failing API tests**

  Cover auth/origin, strict bodies, profile/session ownership, exact matcher derivation from the pending durable call, remembered allow and deny, deny precedence, pagination, revoke idempotency, bounded audit views, invalid IDs, and safe error objects. Assert no endpoint accepts an arbitrary absolute path or raw command string as a stored matcher.

- [ ] **Step 2: Verify RED**

  Run: `python -m pytest tests/integration/test_service_api.py -q`

  Expected: FAIL with missing permission resources and remember field.

- [ ] **Step 3: Implement facade and routes**

  Derive remembered rules only from a pending call already owned by the authenticated profile and session. Persist the explicit user choice before resuming the call; if resume conflicts, keep the auditable rule because the user independently authorized it.

- [ ] **Step 4: Verify GREEN and commit**

  Run: `python -m pytest tests/integration/test_service_api.py -q`

  Expected: PASS.

  Commit: `feat(service): expose permission controls`

## Task 7: Permission CLI and Documentation

**Files:**
- Modify: `src/cli/client.py`
- Modify: `src/cli/main.py`
- Modify: `docs/local-agent.md`
- Modify: `README.md`
- Modify: `README.zh-CN.md`
- Modify: `tests/unit/cli/test_client.py`
- Modify: `tests/integration/test_project_layout.py`

**Interfaces:**
- Produces: `harness permission list|revoke`, `harness audit list`, and `harness approve --remember session|always`; human and stable JSON rendering.

- [ ] **Step 1: Write failing client/CLI/documentation tests**

  Pin request shapes, pagination, redaction, exit codes, remembered approval, and command-tree presence. Ensure examples configure an explicit workspace, explain default decisions, and never suggest a shell string, home-directory indexing, `0.0.0.0`, or a literal credential.

- [ ] **Step 2: Verify RED**

  Run: `python -m pytest tests/unit/cli/test_client.py tests/integration/test_project_layout.py -q`

  Expected: FAIL because permission/audit CLI commands and docs are absent.

- [ ] **Step 3: Implement client, commands, and docs**

  Keep raw arguments and secrets out of Rich and JSON output. Explain that revocation affects future dispatch and that already completed side effects cannot be undone.

- [ ] **Step 4: Full verification and commit**

  Run:

  ```powershell
  ruff format --check .
  ruff check .
  python -m mypy src
  python -m pytest -q -p no:cacheprovider
  harness --help
  ```

  Expected: all commands exit 0; packaged help lists `permission` and `audit` plus the existing commands.

  Commit: `docs: explain permissions and local tools`

## Self-review Record

- Spec coverage: this plan implements delivery phase 2 only. It covers persistent policy, audit, workspace file/search/patch, Git status, and native command tools. Web, MCP, routing, memory, durable task limits/backup, and Web UI remain separate plans.
- Step scan: each task has one RED/GREEN cycle and an independently reviewable deliverable; implementation bodies are omitted where signatures and tests determine them.
- Type consistency: Task 1 policy values flow to Task 2's evaluator, Task 5's gateway, Task 6's API, and Task 7's CLI without alternate decision types.
- Review focus: path escape, precedence/revocation, shell interpretation, process cleanup, and corrupt/redaction failures are each pinned to an owning task.
- Proportion: exact security invariants and public interfaces are specified; private algorithms remain with the implementer.
