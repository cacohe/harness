# Local Service and CLI Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship a loopback-only local Harness service and a complete session-oriented CLI with durable events, approvals, cancellation, artifact reads, diagnostics, and restart-safe session discovery.

**Architecture:** Add `src/service` as a product control plane around the existing `Agent` facade and add `src/cli` as an HTTP/SSE client of that service. A separate SQLite control store owns session metadata and durable service events; the existing run journal remains authoritative for run execution. FastAPI handlers translate transport values into typed application calls and never duplicate runtime transitions.

**Tech Stack:** Python 3.11+, FastAPI, Uvicorn, HTTPX, Typer, Rich, SQLite, pytest, mypy, Ruff.

**Spec:** `docs/superpowers/specs/2026-11-28-personal-agent-design.md`

## Global Constraints

- The server binds only to `127.0.0.1`; non-loopback bind values are rejected before startup.
- Every `/v1` endpoint except `/v1/health` requires a bearer token compared in constant time.
- The bearer token is loaded through a `TokenStore` port and is never stored in SQLite or logged.
- Core and current application execution semantics must not import FastAPI, Typer, HTTPX, or Rich.
- The run journal and tool-execution database retain their current atomicity and ownership rules.
- Service event payloads contain metadata and identifiers only; clients fetch authoritative `RunState` separately.
- Request bodies, event payloads, and list sizes have explicit bounds.
- The CLI supports both Rich human output and stable JSON output.
- Token-delta streaming is out of scope; SSE reports durable state transitions only.
- Phase one introduces no memory index, built-in write tools, model router, recurring scheduler, or web UI.

## Review Focus

- A hostile browser origin with a valid loopback route must still fail authentication and origin checks; pin this in Task 6 API tests.
- An SSE reconnect after service restart must resume after `Last-Event-ID` without duplicating older durable events; pin this in Task 3 store tests and Task 7 API tests.
- Repeating a submission with the same idempotency key must return the same run rather than create a second run; pin this in Task 6 API tests.
- A client disconnect or Ctrl+C must not cancel an already accepted run unless it explicitly calls cancellation; pin this in Task 8 CLI integration tests.
- Corrupt control-store rows or an invalid bearer token must fail closed without exposing database paths or secrets; pin this in Tasks 2, 3, and 6.

---

## Planned File Structure

```text
src/service/
  __init__.py          public service types only
  config.py            immutable local product configuration and TOML loading
  auth.py              TokenStore port, keyring adapter, and bearer verification
  control_store.py     SQLite sessions and durable service events
  serialization.py     bounded RunState and artifact transport projections
  facade.py            typed orchestration over Agent and control store
  composition.py       production service composition and resource ownership
  api.py               FastAPI routes, exception mapping, and lifespan
  sse.py               durable event-stream encoding and reconnect loop
  instance_lock.py     Windows-safe single-instance lock
src/cli/
  __init__.py
  client.py            HTTP/SSE client with typed errors
  render.py            Rich and JSON rendering only
  main.py              Typer commands and exit-code mapping
tests/unit/service/
tests/unit/cli/
tests/integration/test_local_service.py
tests/integration/test_cli_service.py
```

## Task 1: Packaging and Product Configuration

**Files:**
- Modify: `pyproject.toml`
- Create: `src/service/__init__.py`
- Create: `src/service/config.py`
- Create: `src/cli/__init__.py`
- Create: `tests/unit/service/test_config.py`

**Interfaces:**
- Consumes: existing `ApplicationConfig` path and limit values.
- Produces: `ServicePaths`, `LocalServiceConfig`, and `load_service_config(path: Path) -> LocalServiceConfig`.

- [ ] **Step 1: Write failing configuration tests**

  Add tests named `test_load_service_config_resolves_paths_against_config_file`,
  `test_service_config_rejects_non_loopback_bind`, `test_service_config_rejects_shared_databases`,
  `test_service_config_rejects_unknown_keys`, and `test_service_config_bounds_request_and_list_limits`.
  Assert a fixed default host of `127.0.0.1`, port `8765`, and absolute paths for
  `harness.db`, `tool-executions.db`, `control.db`, and `artifacts`.

- [ ] **Step 2: Run the focused tests and verify the module is missing**

  Run: `uv run --locked python -m pytest tests/unit/service/test_config.py -q`

  Expected: FAIL because `src.service.config` does not exist.

- [ ] **Step 3: Add packaging and runtime dependencies**

  Add compatible bounded dependencies for FastAPI, Uvicorn, HTTPX, Typer, Rich, and keyring;
  configure a build backend and the console entry point `harness = "src.cli.main:main"`. Keep
  Python `>=3.11` and regenerate `uv.lock` with `uv lock`.

- [ ] **Step 4: Implement immutable configuration values**

  Implement:

  ```python
  @dataclass(frozen=True, slots=True)
  class ServicePaths:
      run_db: Path
      tool_db: Path
      control_db: Path
      artifact_root: Path


  @dataclass(frozen=True, slots=True)
  class LocalServiceConfig:
      host: str
      port: int
      profile_id: str
      model: str
      system_prompt: str
      paths: ServicePaths
      max_request_bytes: int
      max_list_items: int
      event_poll_seconds: float


  def load_service_config(path: Path) -> LocalServiceConfig: ...
  ```

  Use `tomllib`, reject unknown fields, resolve relative data paths against the config file's
  parent, and reject symlinked/non-directory data parents when they are first created.

- [ ] **Step 5: Run configuration tests and static checks**

  Run: `uv run --locked python -m pytest tests/unit/service/test_config.py -q`

  Expected: PASS.

  Run: `uv run --locked ruff check src/service/config.py tests/unit/service/test_config.py`

  Expected: PASS.

- [ ] **Step 6: Commit**

  ```bash
  git add pyproject.toml uv.lock src/service src/cli tests/unit/service/test_config.py
  git commit -m "feat(service): add local product configuration"
  ```

## Task 2: Local Authentication and Origin Policy

**Files:**
- Create: `src/service/auth.py`
- Create: `tests/unit/service/test_auth.py`

**Interfaces:**
- Consumes: `LocalServiceConfig.profile_id`.
- Produces: `TokenStore`, `KeyringTokenStore`, `MemoryTokenStore`, `LocalAuthenticator`, and
  `allowed_origin(origin: str | None, port: int) -> bool`.

- [ ] **Step 1: Write failing authentication tests**

  Test token generation at exactly 32 random bytes, stable reload, constant-time comparison via a
  patched `hmac.compare_digest`, missing/malformed bearer headers, rejected `null` and remote
  origins, accepted absent origins for non-browser clients, and accepted exact loopback origins for
  the configured port. Add a corrupt-token test that asserts the exception contains neither token
  content nor keyring service identifiers.

- [ ] **Step 2: Verify tests fail**

  Run: `uv run --locked python -m pytest tests/unit/service/test_auth.py -q`

  Expected: FAIL because `src.service.auth` does not exist.

- [ ] **Step 3: Implement the token port and adapters**

  Implement:

  ```python
  class TokenStore(Protocol):
      def load_or_create(self, profile_id: str) -> str: ...


  class KeyringTokenStore:
      def load_or_create(self, profile_id: str) -> str: ...


  class MemoryTokenStore:
      def load_or_create(self, profile_id: str) -> str: ...


  class LocalAuthenticator:
      def __init__(self, token: str, *, port: int) -> None: ...
      def authorize(self, authorization: str | None, origin: str | None) -> None: ...


  def allowed_origin(origin: str | None, port: int) -> bool: ...
  ```

  Encode generated tokens with URL-safe Base64, use the keyring service `agent-harness.local`, and
  expose one public `AuthenticationError` with no secret-bearing detail.

- [ ] **Step 4: Run tests and type checks**

  Run: `uv run --locked python -m pytest tests/unit/service/test_auth.py -q`

  Expected: PASS.

  Run: `uv run --locked python -m mypy src/service/auth.py`

  Expected: PASS.

- [ ] **Step 5: Commit**

  ```bash
  git add src/service/auth.py tests/unit/service/test_auth.py
  git commit -m "feat(service): secure the loopback API"
  ```

## Task 3: Durable Control Store and Event Cursor

**Files:**
- Create: `src/service/control_store.py`
- Create: `tests/unit/service/test_control_store.py`

**Interfaces:**
- Consumes: `Observation` from `src.application.observability`.
- Produces: `SessionRecord`, `ServiceEvent`, `SQLiteControlStore`, and a `PostCommitObserver`
  implementation via `SQLiteControlStore.observe(observation: Observation) -> None`.

- [ ] **Step 1: Write failing store tests**

  Cover schema creation, session upsert/list/touch/delete, deterministic descending updated order,
  bounded pagination, event append, read-after-cursor, observer idempotency on
  `(run_id, journal_version, journal_sequence, kind)`, restart persistence, corrupt row rejection,
  and two simultaneous readers. Assert `read_events(after_id=event.id)` never returns that event
  again.

- [ ] **Step 2: Verify tests fail**

  Run: `uv run --locked python -m pytest tests/unit/service/test_control_store.py -q`

  Expected: FAIL because `src.service.control_store` does not exist.

- [ ] **Step 3: Implement control-store records and lifecycle**

  Implement:

  ```python
  @dataclass(frozen=True, slots=True)
  class SessionRecord:
      session_id: str
      profile_id: str
      title: str | None
      created_at: str
      updated_at: str


  @dataclass(frozen=True, slots=True)
  class ServiceEvent:
      event_id: int
      kind: str
      session_id: str
      run_id: str
      status: str
      journal_version: int
      journal_sequence: int
      created_at: str


  class SQLiteControlStore:
      async def open(self) -> None: ...
      async def close(self) -> None: ...
      async def upsert_session(self, record: SessionRecord) -> SessionRecord: ...
      async def list_sessions(
          self, *, limit: int, before: str | None
      ) -> tuple[SessionRecord, ...]: ...
      async def delete_session(self, session_id: str) -> bool: ...
      async def observe(self, observation: Observation) -> None: ...
      async def read_events(
          self, *, run_id: str, after_id: int, limit: int
      ) -> tuple[ServiceEvent, ...]: ...
  ```

  Use WAL, foreign keys, explicit schema versioning, parameterized SQL, and `asyncio.to_thread` for
  blocking SQLite work. Do not store message bodies or model output.

- [ ] **Step 4: Run store tests**

  Run: `uv run --locked python -m pytest tests/unit/service/test_control_store.py -q`

  Expected: PASS.

- [ ] **Step 5: Commit**

  ```bash
  git add src/service/control_store.py tests/unit/service/test_control_store.py
  git commit -m "feat(service): persist sessions and run events"
  ```

## Task 4: Transport Projections

**Files:**
- Create: `src/service/serialization.py`
- Create: `tests/unit/service/test_serialization.py`

**Interfaces:**
- Consumes: `RunState`, `ToolCallState`, `ArtifactRef`, and `ServiceEvent`.
- Produces: `run_view(state: RunState) -> dict[str, JsonValue]`,
  `event_view(event: ServiceEvent) -> dict[str, JsonValue]`, and bounded artifact views.

- [ ] **Step 1: Write failing projection tests**

  Build states for running, waiting approval, completed, failed, and cancelled runs. Assert stable
  snake-case keys, no host paths, no raw tool arguments, no model provider response object, bounded
  failure details, sorted tool calls, and artifact metadata containing IDs, media type, hash, and
  size but no repository location.

- [ ] **Step 2: Verify tests fail**

  Run: `uv run --locked python -m pytest tests/unit/service/test_serialization.py -q`

  Expected: FAIL because `src.service.serialization` does not exist.

- [ ] **Step 3: Implement bounded projections**

  Implement the three projection functions without generic `dataclasses.asdict`; explicitly select
  every public field. Cap public failure detail at 4 KiB and artifact lists at the configured list
  limit, returning `truncated: true` when necessary.

- [ ] **Step 4: Run tests and commit**

  Run: `uv run --locked python -m pytest tests/unit/service/test_serialization.py -q`

  Expected: PASS.

  ```bash
  git add src/service/serialization.py tests/unit/service/test_serialization.py
  git commit -m "feat(service): add bounded API projections"
  ```

## Task 5: Service Facade and Production Composition

**Files:**
- Create: `src/service/facade.py`
- Create: `src/service/composition.py`
- Create: `tests/unit/service/test_facade.py`
- Create: `tests/integration/test_service_composition.py`

**Interfaces:**
- Consumes: `Agent`, `AgentSession`, `SQLiteControlStore`, existing production composition ports,
  and `CompositeObserver`.
- Produces: `LocalAgentService`, `ServiceDependencies`, and
  `create_local_service(config: LocalServiceConfig, dependencies: ServiceDependencies) -> LocalAgentService`.

- [ ] **Step 1: Write failing facade tests**

  Test explicit session creation, idempotent message submission, lazy reopen after process-style
  facade recreation, current-run lookup, approval ownership checks, cancellation, artifact
  detachment, session listing, and closing every open session exactly once. Verify the control store
  is not authoritative for run state.

- [ ] **Step 2: Write failing composition test**

  Compose with fake model/tools and real temporary SQLite/filesystem adapters. Submit a message,
  close the service, rebuild it from the same paths, reopen the session, and assert the same terminal
  run is returned and service events remain readable.

- [ ] **Step 3: Verify tests fail**

  Run: `uv run --locked python -m pytest tests/unit/service/test_facade.py tests/integration/test_service_composition.py -q`

  Expected: FAIL because facade and composition modules do not exist.

- [ ] **Step 4: Implement the service facade**

  Implement:

  ```python
  class LocalAgentService:
      async def create_session(self, *, title: str | None = None) -> SessionRecord: ...
      async def list_sessions(
          self, *, limit: int, before: str | None = None
      ) -> tuple[SessionRecord, ...]: ...
      async def submit(self, session_id: str, message: str, submission_id: str) -> RunState: ...
      async def current_run(self, session_id: str) -> RunState | None: ...
      async def decide(
          self, session_id: str, run_id: str, tool_call_id: str, approved: bool
      ) -> RunState: ...
      async def cancel(self, session_id: str, run_id: str) -> RunState: ...
      async def close(self) -> None: ...
  ```

  Cache `AgentSession` handles behind an async lock. Always reconstruct typed IDs at the boundary.
  Persist session metadata only after `Agent.open_session` succeeds.

- [ ] **Step 5: Implement production service composition**

  Define `ServiceDependencies` for model, tools, tokenizer/counter, IDs, clock, optional skills, and
  token store. Open `SQLiteRunJournal` explicitly so the same journal is injected into
  `BoundedContextProvider` and `create_production_agent`. Combine the control store observer with
  optional metrics through `CompositeObserver` and make resource ownership single and explicit.

- [ ] **Step 6: Run focused and existing composition tests**

  Run: `uv run --locked python -m pytest tests/unit/service/test_facade.py tests/integration/test_service_composition.py tests/integration/test_production_composition.py -q`

  Expected: PASS.

- [ ] **Step 7: Commit**

  ```bash
  git add src/service/facade.py src/service/composition.py tests/unit/service/test_facade.py tests/integration/test_service_composition.py
  git commit -m "feat(service): compose the local agent control plane"
  ```

## Task 6: Versioned HTTP API

**Files:**
- Create: `src/service/api.py`
- Create: `tests/unit/service/test_api.py`

**Interfaces:**
- Consumes: `LocalAgentService`, `LocalAuthenticator`, transport projections.
- Produces: `create_app(service: LocalAgentService, authenticator: LocalAuthenticator, *, max_request_bytes: int, max_list_items: int) -> FastAPI`.

- [ ] **Step 1: Write failing route tests**

  Cover health, authentication, origin policy, request-size rejection, session creation/listing,
  idempotent message replay, current run, approval, denial, cancellation, invalid IDs, missing
  ownership, terminal-run conflicts, and closed-service mapping. Assert stable JSON error objects
  `{ "error": { "code": ..., "message": ... } }` without exception strings or filesystem paths.

- [ ] **Step 2: Verify tests fail**

  Run: `uv run --locked python -m pytest tests/unit/service/test_api.py -q`

  Expected: FAIL because `src.service.api` does not exist.

- [ ] **Step 3: Implement `/v1` routes and exception mapping**

  Use exact request models with forbidden extra fields and bounded strings. Return `202` for a newly
  accepted non-terminal run, `200` for terminal/idempotently replayed results, `401` for missing or
  invalid credentials, `403` for origins, `404` for unknown ownership, `409` for invalid lifecycle
  state, and `413` for size limits. Keep `/v1/health` content-free and unauthenticated.

- [ ] **Step 4: Run API tests and static checks**

  Run: `uv run --locked python -m pytest tests/unit/service/test_api.py -q`

  Expected: PASS.

  Run: `uv run --locked python -m mypy src/service/api.py`

  Expected: PASS.

- [ ] **Step 5: Commit**

  ```bash
  git add src/service/api.py tests/unit/service/test_api.py
  git commit -m "feat(service): expose the versioned local API"
  ```

## Task 7: Durable SSE Run Events

**Files:**
- Create: `src/service/sse.py`
- Modify: `src/service/api.py`
- Create: `tests/unit/service/test_sse.py`
- Modify: `tests/unit/service/test_api.py`

**Interfaces:**
- Consumes: `SQLiteControlStore.read_events`, `ServiceEvent`, `event_view`.
- Produces: `event_stream(store: SQLiteControlStore, run_id: str, after_id: int, *, poll_seconds: float) -> AsyncIterator[bytes]` and `GET /v1/runs/{run_id}/events`.

- [ ] **Step 1: Write failing SSE tests**

  Assert canonical `id`, `event`, and one-line JSON `data`; monotonic IDs; heartbeat comments; no
  duplicate after reconnect; rejection of negative/invalid `Last-Event-ID`; authorization before
  streaming; prompt cancellation on client disconnect; and reconnect after closing/reopening the
  SQLite store.

- [ ] **Step 2: Verify tests fail**

  Run: `uv run --locked python -m pytest tests/unit/service/test_sse.py tests/unit/service/test_api.py -q`

  Expected: FAIL because `src.service.sse` does not exist and the route is absent.

- [ ] **Step 3: Implement the durable polling stream**

  Read at most 128 events per iteration, advance the cursor only after encoding an event, emit a
  heartbeat every 15 seconds without an ID, and propagate cancellation. The route accepts either
  `Last-Event-ID` or `after`, rejecting disagreement when both are supplied.

- [ ] **Step 4: Run SSE tests and commit**

  Run: `uv run --locked python -m pytest tests/unit/service/test_sse.py tests/unit/service/test_api.py -q`

  Expected: PASS.

  ```bash
  git add src/service/sse.py src/service/api.py tests/unit/service/test_sse.py tests/unit/service/test_api.py
  git commit -m "feat(service): stream durable run events"
  ```

## Task 8: Typed CLI Client and Chat Workflow

**Files:**
- Create: `src/cli/client.py`
- Create: `src/cli/render.py`
- Create: `src/cli/main.py`
- Create: `tests/unit/cli/test_client.py`
- Create: `tests/unit/cli/test_main.py`
- Create: `tests/integration/test_cli_service.py`

**Interfaces:**
- Consumes: the `/v1` API and SSE contract.
- Produces: `LocalApiClient`, Typer `app`, `main() -> None`, stable exit codes, and JSON rendering.

- [ ] **Step 1: Write failing client tests**

  Test bearer headers, request timeouts, bounded response parsing, error-code preservation, SSE
  reconnect with the last delivered event ID, malformed server payload rejection, and client close.

- [ ] **Step 2: Write failing CLI tests**

  Test `chat`, `session list`, `session resume`, `approve`, `deny`, `cancel`, and `--json`. Assert
  Ctrl+C exits with code 130 but does not call the cancellation endpoint, while explicit `/cancel`
  does. Assert secret tokens never appear in Rich or JSON output.

- [ ] **Step 3: Verify tests fail**

  Run: `uv run --locked python -m pytest tests/unit/cli tests/integration/test_cli_service.py -q`

  Expected: FAIL because the CLI modules do not exist.

- [ ] **Step 4: Implement the typed HTTP/SSE client**

  Implement methods matching the service operations, with one `ApiError(code: str, message: str,
  status: int)` public error. Bound response bodies before JSON decoding and reconnect SSE only for
  transport errors, never for authentication or schema errors.

- [ ] **Step 5: Implement rendering and commands**

  Keep rendering free of network calls. `chat` creates or resumes a session, submits with a fresh
  UUID submission ID, renders durable events, fetches authoritative state, prompts for pending
  approval, and displays artifact references without automatically saving them.

- [ ] **Step 6: Run CLI tests**

  Run: `uv run --locked python -m pytest tests/unit/cli tests/integration/test_cli_service.py -q`

  Expected: PASS.

- [ ] **Step 7: Commit**

  ```bash
  git add src/cli tests/unit/cli tests/integration/test_cli_service.py
  git commit -m "feat(cli): add local agent chat and controls"
  ```

## Task 9: Process Ownership, `serve`, and `doctor`

**Files:**
- Create: `src/service/instance_lock.py`
- Modify: `src/service/composition.py`
- Modify: `src/cli/main.py`
- Create: `tests/unit/service/test_instance_lock.py`
- Modify: `tests/unit/cli/test_main.py`
- Create: `tests/integration/test_local_service.py`

**Interfaces:**
- Consumes: local service composition and Uvicorn.
- Produces: `SingleInstanceLock`, `harness serve`, and `harness doctor`.

- [ ] **Step 1: Write failing ownership and diagnostics tests**

  Test one lock holder, rejection of a second live process, stale-lock recovery without deleting an
  unrelated file, release after normal and exceptional shutdown, SIGINT/CTRL_BREAK graceful close,
  and `doctor` checks for config, credential access, directory writability, SQLite integrity, model
  configuration, and service reachability. Diagnostic output must redact paths outside the data root
  and all token values.

- [ ] **Step 2: Verify tests fail**

  Run: `uv run --locked python -m pytest tests/unit/service/test_instance_lock.py tests/unit/cli/test_main.py tests/integration/test_local_service.py -q`

  Expected: FAIL because the instance lock and commands are absent.

- [ ] **Step 3: Implement single-process ownership**

  Implement:

  ```python
  class SingleInstanceLock:
      def __init__(self, path: Path) -> None: ...
      def acquire(self) -> None: ...
      def release(self) -> None: ...
      def __enter__(self) -> SingleInstanceLock: ...
      def __exit__(self, *_args: object) -> None: ...
  ```

  Use an OS file lock, not PID existence alone. Never unlink a path that was not created and locked
  by this component.

- [ ] **Step 4: Implement `serve` and `doctor`**

  `serve` loads config, acquires the lock, gets the token, composes the service, creates the app, and
  runs Uvicorn with access-log authorization headers suppressed. Ensure shutdown awaits service
  close. `doctor` performs read-only checks unless `--repair` is explicitly supplied; repair is out
  of scope for this phase and should return an explanatory nonzero result.

- [ ] **Step 5: Run process tests and commit**

  Run: `uv run --locked python -m pytest tests/unit/service/test_instance_lock.py tests/unit/cli/test_main.py tests/integration/test_local_service.py -q`

  Expected: PASS.

  ```bash
  git add src/service/instance_lock.py src/service/composition.py src/cli/main.py tests/unit/service/test_instance_lock.py tests/unit/cli/test_main.py tests/integration/test_local_service.py
  git commit -m "feat(service): own and diagnose the local daemon"
  ```

## Task 10: Documentation and Full Verification

**Files:**
- Modify: `README.md`
- Modify: `README.zh-CN.md`
- Create: `docs/local-agent.md`
- Modify: `.env.example`

**Interfaces:**
- Consumes: all phase-one commands and configuration.
- Produces: installation, configuration, security, recovery, and CLI usage documentation.

- [ ] **Step 1: Add a documentation smoke test**

  Add `tests/integration/test_project_layout.py` assertions that documented config keys match
  `LocalServiceConfig`, every documented CLI command exists in Typer's command tree, and examples do
  not bind `0.0.0.0` or contain literal credentials.

- [ ] **Step 2: Verify the smoke test fails before documentation is updated**

  Run: `uv run --locked python -m pytest tests/integration/test_project_layout.py -q`

  Expected: FAIL on missing local-agent documentation or command/config references.

- [ ] **Step 3: Document first-run and recovery workflows**

  Cover config creation, credential storage, `serve`, `chat`, resuming sessions, approvals,
  cancellation, database and artifact locations, backup prerequisites, diagnostic behavior, and the
  explicit phase-one limits. State that the service is loopback-only and not safe to expose through
  a reverse proxy.

- [ ] **Step 4: Run the complete verification suite**

  Run:

  ```powershell
  uv sync --locked
  uv run --locked ruff format --check .
  uv run --locked ruff check .
  uv run --locked mypy src
  uv run --locked python -m pytest -q -p no:cacheprovider
  ```

  Expected: every command exits 0.

- [ ] **Step 5: Exercise the packaged entry point**

  Run: `uv run --locked harness --help`

  Expected: exit 0 and list `serve`, `chat`, `session`, `approve`, `deny`, `cancel`, and `doctor`.

- [ ] **Step 6: Commit**

  ```bash
  git add README.md README.zh-CN.md docs/local-agent.md .env.example tests/integration/test_project_layout.py
  git commit -m "docs: explain the local personal agent"
  ```

## Self-review Record

- Spec coverage: this plan deliberately covers only delivery phase 1. Permission persistence,
  built-in write tools, model routing, memory, background-task control, and the web UI require
  separate plans after this API foundation ships.
- Step scan: each task ends in an independently testable artifact and a focused commit.
- Type consistency: `LocalAgentService`, `SQLiteControlStore`, `LocalAuthenticator`, and
  `LocalApiClient` are the only cross-task product interfaces in this phase.
- Review focus: each listed failure mode is assigned to an explicit test task.
- Proportion: implementation bodies are omitted except where exact public signatures or fixed
  security values are part of the design decision.
