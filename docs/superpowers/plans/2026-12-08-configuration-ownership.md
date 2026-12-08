# Configuration Ownership Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Unify Harness configuration ownership across CLI, desktop, and browser while migrating legacy settings safely.

**Architecture:** A canonical TOML repository resolves user settings and writes them atomically. `control.db` stores workspace grants and approvals; the model service reads the canonical route for all entry points. Migration imports the current effective desktop choices once, and run recovery preserves the accepted model binding.

**Tech Stack:** Python 3.11, SQLite, FastAPI, Typer, React, Electron, pytest, Node test runner.

**Spec:** `docs/superpowers/specs/2026-12-08-configuration-ownership-design.md`

## Global Constraints

- Preserve legacy TOML input and explicitly configured database paths.
- Never save raw credentials in TOML, SQLite, logs, or UI responses.
- Preserve loopback-only service binding and existing workspace path validation.
- Existing persisted stores must not be destroyed by migration.

## Review Focus

- Configuration file changes during a settings save must fail without overwriting external edits.
- A locked credential vault must not silently select a different credential.
- Missing or symlinked workspace paths must not become authorized.
- A crash between old-store read and new-store write must be safe to retry.
- An in-flight run resumed after restart must use its accepted model route or fail clearly.

---

### Task 1: Canonical configuration repository

**Files:** `src/service/config.py`, new `src/service/configuration.py`, `src/cli/main.py`, tests under `tests/unit/service/` and `tests/unit/cli/`.

**Interfaces:** `load_effective_config(path)`, `save_model_config(path, model, api_base, credential_ref, expected_revision)`, `config show --origin`, `config migrate --dry-run`.

- [x] Write and run failing tests for structured TOML, old TOML compatibility, source reporting, atomic settings updates, and stale-write refusal.
- [x] Implement the parser, writer, and CLI inspection/migration preview.
- [x] Run targeted tests, then the full Python suite.

### Task 2: Workspace grant ownership and legacy migration

**Files:** `src/service/control_store.py`, `src/service/composition.py`, `src/desktop/settings.py`, `src/cli/main.py`, related service and CLI tests.

**Interfaces:** `list_workspace_grants(profile_id)`, `replace_workspace_grants(profile_id, grants)`, versioned one-time import, `workspace add/list/remove`.

- [x] Write and run failing tests for both legacy precedence paths, invalid folders, idempotent retry, and shared CLI/desktop result.
- [x] Implement durable grants and migration without changing existing run databases.
- [x] Run targeted tests, then the full Python suite.

### Task 3: Shared model settings and credentials

**Files:** `src/service/model_settings.py`, `src/service/server.py`, `src/service/api.py`, `src/desktop/settings.py`, `src/cli/main.py`, `web/src/app/`, related tests.

**Interfaces:** one model settings service for desktop and standalone `serve`, a single API representation with origin and credential status.

- [x] Write and run failing tests for parity among entry points, legacy preference import, missing vault, and secret redaction.
- [x] Replace the workbench JSON and native desktop model override writes with canonical TOML writes.
- [x] Run Python, Web, and Electron tests.

### Task 4: Durable model binding and UI preferences

**Files:** `src/service/model_settings.py`, `src/service/control_store.py`, `desktop/preferences.cjs`, `desktop/main.cjs`, integration and Node tests.

**Interfaces:** accepted run route persisted without secret in `control.db`; combined `ui.json` with legacy preference import. The exact `harness.db` v7 journal schema stays intact.

- [x] Write and run failing restart and preference migration tests.
- [x] Implement durable binding and combined preference storage.
- [x] Run the complete test, type-check, lint, and build gates.
