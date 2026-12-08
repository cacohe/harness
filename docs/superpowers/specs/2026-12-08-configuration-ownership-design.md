# Configuration Ownership Design

## Intent

Make CLI, desktop, and browser settings resolve the same effective configuration. Give each persistent value one owner so users can inspect and back up their setup without learning entry-point-specific precedence.

## Current state

`harness.toml` supplies service defaults and workspaces. Native desktop settings override model, endpoint, key, and workspaces in `control.db.desktop_settings`. The desktop workbench additionally overrides model and endpoint in a profile-hashed JSON file. Standalone `serve` uses TOML and process environment instead. Appearance and panel state are separate Electron JSON files.

## Decision

1. The selected TOML file owns non-secret user settings: profile, storage root, service limits, default model, endpoint, system prompt, and an explicit credential reference. The CLI and settings UI write this file through one validated, atomic writer. Legacy `harness.toml` remains readable; `--config` selects the single active file.
2. `control.db` owns workspace grants, remembered permissions, audit, and session metadata. A workspace in legacy TOML or desktop settings is imported once, with the native desktop list taking precedence where it existed. An untrusted project file cannot grant access. Project-level config is deferred.
3. OS credential storage owns desktop secrets. Explicit environment references support headless service use. Secret values never enter TOML, SQLite, UI responses, logs, or the Electron process.
4. `harness.db` owns the integrity-checked run journal. `control.db` stores each active run's model, endpoint, and credential reference so recovery can retain the selected route without changing the exact v7 journal schema. The binding is removed when the run ends. `tool-executions.db` remains the separate side-effect claim store.
5. Electron owns only presentation state in one `ui.json`, migrating `appearance.json` and `panels.json` when first read.

## Compatibility and migration

- Migration precedence for the model: workbench JSON, native desktop row, then legacy TOML. Workspace precedence: native desktop row, then legacy TOML. A legacy credential is moved or referenced without exposing it. Missing or locked vault credentials produce an actionable repair state, never a silent switch.
- A dry-run command shows the selected values and sources. Migration backs up old settings and is idempotent. The old stores cease to affect the effective configuration after migration; they remain available for rollback.
- Existing explicit storage paths remain supported. New configurations can select one `data_root`; no database is moved implicitly.
- Configuration writes reject stale versions and invalid routes. Edits affect new runs; in-flight runs retain their selected route.

## Out of scope

Team-shared project configuration, remote multi-user policy, database consolidation, and new model provider protocols.

## Acceptance

CLI, desktop, and browser report the same model, endpoint, workspaces, and source for the same profile. Existing installations retain their effective model and workspace access after migration. Restart recovery does not select a different model for an in-flight run. A fresh install creates only the canonical config, databases, artifacts, and one Electron UI preference file as needed.
