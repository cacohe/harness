# Single-Machine Personal Agent Design

## Intent

Turn the existing Harness runtime into a complete, daily-usable, single-user personal agent
without weakening the runtime's reliability boundaries. The product runs entirely on one Windows
machine, uses cloud models by default with an optional local model, and exposes a complete CLI
before adding a web UI.

The existing `src/core`, `src/application`, and `src/adapters` packages remain the execution
engine. Product concerns such as HTTP, local authentication, user preferences, permissions,
personal memory, and client presentation stay outside Core.

## Goals

- Run a loopback-only local agent service with durable sessions and tasks.
- Provide a complete CLI for chat, recovery, approval, artifacts, memory, and diagnostics.
- Ship safe file, workspace-search, command, web-read/search, and MCP capabilities.
- Apply explainable, persistent, least-privilege rules before every tool side effect.
- Add user-controlled long-term memory with source attribution and deletion.
- Route between a cloud LiteLLM model and an optional local model without leaking sensitive data.
- Support bounded background tasks that survive client disconnection and service restart.
- Make failures diagnosable through structured events, audit records, metrics, and support bundles.
- Add a web UI only after the service API and CLI behavior are stable.

## Non-goals for the First Release

- Multi-agent orchestration.
- Built-in email, calendar, or messaging-provider SDKs; these remain MCP extensions.
- Public-network or multi-user deployment.
- Voice, mobile clients, or remote access.
- Cron scheduling, infinite autonomous loops, or unbounded background activity.
- A vector database; the first retrieval implementation uses SQLite FTS.
- An extension marketplace or automatic installation of third-party tools.

## Anti-goals

- Do not allow a model to grant itself permissions or alter policy enforcement.
- Do not index the user's home directory or sensitive locations by default.
- Do not store credentials in SQLite, TOML, logs, artifacts, or model context.
- Do not duplicate runtime state machines in HTTP handlers, CLI code, or the future web UI.
- Do not make destructive or externally visible actions silent.
- Do not couple Core to FastAPI, CLI libraries, Windows credential APIs, or a specific model.

## Selected Approach

Three product shapes were considered:

1. A CLI directly embedded around `Agent`: fastest, but weak for background work, multiple clients,
   approval delivery, and a future UI.
2. A loopback local service with CLI and later web clients: selected because it gives every client
   the same durable API and matches the existing async runtime.
3. A desktop shell first: better initial presentation, but packaging and UI work would delay the
   safety, recovery, and tool foundations.

Delivery order is local service, complete CLI, and then web UI.

## System Shape

```text
CLI (first)                         Web UI (later)
      \                              /
       +--- loopback HTTP + SSE ----+
                     |
     session / task / approval / configuration API
                     |
 permission policy / memory / tool registry / model routing
                     |
             existing Harness runtime
                     |
 LiteLLM / local model / MCP / Docker / SQLite / artifacts
```

The service listens only on `127.0.0.1`. It generates a local bearer credential on first start,
stores it through the operating-system credential provider, rejects unapproved origins, and never
uses cookies. HTTP handlers translate requests into application-service calls; they do not decide
execution transitions themselves.

## Service Boundary

The first stable API namespace is `/v1`. It includes:

- `POST /v1/sessions`, `GET /v1/sessions`, and session lifecycle operations.
- `POST /v1/sessions/{session_id}/messages` for idempotent submission.
- `GET /v1/runs/{run_id}` and `GET /v1/runs/{run_id}/events` using SSE.
- `POST /v1/runs/{run_id}/approvals/{tool_call_id}` and run cancellation.
- Bounded artifact metadata and content-range reads.
- Task, memory, permission, configuration, health, and diagnostic resources as their subsystems
  are introduced.

The initial event stream reports durable run-state changes, tool requests, approval waits, terminal
results, and reconnect positions. Token-delta streaming is deferred until it can preserve the
runtime's commit semantics; model transport streaming must not be presented as durable output.

The service owns a single runtime instance, serializes startup recovery, holds an OS-level
single-instance lock, and shuts down without abandoning active commits.

## Complete CLI

The CLI is a client of the local API, not an alternate composition root. Its first release covers:

```text
harness serve
harness chat
harness session list|resume|delete
harness task list|show|cancel
harness approve|deny
harness artifact show|save
harness memory list|add|forget
harness permission list|revoke
harness doctor
```

`harness chat` can reconnect to an existing session, render durable run events, display pending
approvals, cancel a run, and show bounded artifact previews. Commands support structured JSON
output for scripting in addition to human-readable Rich output.

## Permission Model

Every tool call is classified before execution:

- `allow`: read-only operations with no external side effect.
- `allow-in-workspace`: writes and approved command families under an explicitly selected root.
- `ask`: destructive, sensitive, externally visible, or otherwise unclassified effects.
- `deny`: sensitive paths, blocked commands, forbidden domains, or administratively denied tools.

Rules can apply once, for one session, or persist until revoked. A deny always overrides an allow.
Matching considers tool identity, operation class, normalized paths, command family, destination
domain, and workspace. The model receives a bounded description of effective capabilities but
cannot call policy-management functions.

Audit records contain the decision, matching rule, bounded argument summary, run and tool-call
identity, timestamp, and outcome. Secrets and configured sensitive fields are redacted before
persistence.

## Built-in Capabilities

The first-party tool pack contains:

- bounded file reads and directory listings;
- workspace search;
- patch-based file creation and modification;
- Git status and explicitly classified Git operations;
- command execution with time, output, workspace, and permission bounds;
- web search and bounded page reads;
- artifact reads and export;
- MCP discovery and invocation through the existing adapter.

Path tools resolve real paths before authorization. Indexing and search respect `.gitignore` plus
`.agentignore`. The default deny set includes credential stores, SSH/GPG material, environment
secret files, browser profiles, system directories, and paths outside configured roots.

## Personal Memory and Knowledge

Memory is an application service, not part of `RunState`. It has four sources:

- deletable session summaries;
- user-confirmed preferences;
- indexed content under explicitly selected workspaces or notes roots;
- manually imported Markdown, text, PDF, and Word documents.

The first implementation uses SQLite FTS with recency and workspace relevance. Each returned item
includes source identity and location, timestamps, and a bounded excerpt. A memory record can be
listed, edited, forgotten, exported, or rebuilt. Preference writes require user confirmation and
conflicting facts remain visible instead of being silently overwritten.

The system never automatically indexes the whole home directory. Ignored, binary, hidden-sensitive,
and over-limit inputs are skipped with an explainable diagnostic.

## Models, Privacy, and Cost

The existing LiteLLM gateway remains the cloud-model adapter. A routing service chooses among:

- the configured cloud primary model;
- an optional local privacy/offline model;
- a user-selected per-run override;
- an explicitly configured fallback.

Routing inputs include the task's privacy classification, required tool-call capability, availability,
and user choice. Sensitive tasks cannot be downgraded to a cloud route. Usage, latency, and estimated
cost are recorded per run, with per-run and daily limits. Credentials live in Windows Credential
Manager or process environment only.

## Background Tasks

Background tasks are bounded, one-shot submissions. A task remains observable after the CLI exits,
can request approval, can be cancelled, and reaches a deterministic state after service restart.
Limits cover concurrency, elapsed time, model steps, tool calls, output size, and estimated cost.

Cron, recurring schedules, self-replication, and endless loops remain out of scope until one-shot
task recovery and notification behavior are proven.

## Storage and Lifecycle

Reference deployment layout:

```text
harness.db          existing run journal and session state
tool-executions.db  existing tool idempotency claims
control.db          profiles, tasks, policy, audit, memory, and FTS metadata
artifacts/          existing publication-addressed large content
```

Keeping `control.db` separate avoids changing the run journal's atomicity contract. Cross-store
operations use stable IDs and reconciliation, not distributed transactions. Backup pauses new
submissions, waits for bounded in-flight operations, snapshots all stores, and runs integrity checks.

## Observability and Diagnostics

The product adds structured local logs, run and tool latency, model usage and cost, queue depth,
recovery counts, policy decisions, and bounded error categories. A `doctor` command verifies
configuration, writable locations, database integrity, model connectivity, tool availability, and
artifact access. A support bundle excludes content and credentials by default.

## Verification Strategy

- Unit tests for policy matching, path normalization, redaction, routing, memory ranking, and config.
- API contract tests using fake model, tool, clock, and ID ports.
- CLI tests against an in-process service.
- End-to-end tests for chat, approval, cancellation, artifact retrieval, and reconnect.
- Crash-injection tests around model calls, tool claims, commits, and shutdown.
- Security tests for path traversal, symlink/reparse-point escape, shell classification, origin
  rejection, token leakage, and policy precedence.
- A fixed evaluation set for research, file analysis, safe modification, and tool-failure recovery.

## Delivery Phases

1. Local service foundation and complete session-oriented CLI.
2. Persistent policy engine, audit log, and built-in file/command tools.
3. Web tools, MCP management, and cloud/local model routing.
4. SQLite FTS memory, workspace indexing, and source-aware retrieval.
5. Durable background-task control, limits, notifications, backup, and diagnostics.
6. Web UI using the stable local API.

Each phase ships independently usable, tested behavior. A separate implementation plan owns each
phase so later subsystems do not block a working service and CLI.

## Acceptance Criteria

The first complete release is achieved when a new user can configure and start the service in a few
commands; resume sessions after restart; perform file, command, web, and MCP tasks; understand and
control every side effect; inspect and delete retained knowledge; enforce privacy and cost limits;
and recover from model, tool, or process failure without corrupting durable state.
