# Local Web UI Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add secure browser-session bootstrap, `harness web`, a typed React/Vite shell, and same-origin FastAPI asset delivery that can be installed and run with the existing Python service.

**Architecture:** The long-lived credential remains in Windows Credential Manager. An in-memory browser-session manager issues single-use 60-second grants and 12-hour browser bearer tokens; a new CLI command opens the grant in a URL fragment. A Vite-built React SPA exchanges the grant, stores only the browser token in `sessionStorage`, and is served from the same FastAPI loopback origin.

**Tech Stack:** Python 3.11, FastAPI, Typer, React, TypeScript, Vite, Vitest, Testing Library, npm, Node.js 24

**Spec:** `docs/superpowers/specs/2026-12-01-local-web-ui-design.md`

## Global Constraints

- The service remains bound to exactly `127.0.0.1`; foreign origins fail closed.
- Bootstrap grants expire after 60 seconds and are single-use; browser bearer tokens have an absolute 12-hour lifetime.
- Grants and browser bearer tokens stay in bounded process memory and disappear on service restart.
- The long-lived keyring credential never enters HTML, JavaScript, browser storage, URLs, logs, or control databases.
- Browser credentials use URL fragments only for bootstrap, then `sessionStorage`; credentials never use cookies, query parameters, or `localStorage`.
- A normal new tab requires `harness web`; a browser-restored tab may resume only until server-side expiry or revocation.
- Static assets and the HTML shell are public only on loopback; every user-data API remains Bearer-authenticated.
- Production is a single FastAPI process. Vite is a development/build tool, not a second production service.
- Frontend source lives under `web/`; built package assets live under `src/service/web_dist/`.
- Existing CLI behavior and long-lived Bearer authentication remain compatible.

## Review Focus

- Malformed, expired, replayed, or evicted bootstrap grants must all return the same bounded authentication failure; Task 1 tests each class.
- A browser token expiring while SSE is open must not remain authorized beyond its absolute deadline; Task 2 pins the deadline surfaced to later stream code.
- A URL fragment must never appear in an HTTP request, log, or generated server URL; Tasks 3 and 4 test the exact launch and cleanup behavior.
- SPA fallback must never intercept `/v1`, missing hashed assets, or artifact downloads; Task 5 tests route precedence and `404` behavior.
- A clean checkout must build deterministic frontend assets and include them in the Python wheel; Task 5 tests package contents in CI.

---

## File Structure

- `src/service/browser_sessions.py`: bounded in-memory bootstrap grants, browser tokens, expiry, and revocation.
- `src/service/auth.py`: authentication principal and acceptance of long-lived or browser bearer tokens.
- `src/service/api.py`: grant creation, exchange, revoke endpoints and auth dependency wiring.
- `src/cli/client.py`: browser-session API client calls.
- `src/cli/main.py`: `harness web` command and default-browser launch.
- `src/service/web.py`: static asset resolution, security headers, and known-route SPA fallback.
- `src/service/web_dist/`: packaged Vite production output.
- `web/src/auth/`: bootstrap parsing, exchange, storage, and sign-out behavior.
- `web/src/api/`: bounded JSON decoding and authenticated fetch client.
- `web/src/app/`: bootstrap/recovery shell.
- `web/`: pinned npm, TypeScript, Vite, Vitest, and test configuration.
- `tests/unit/service/test_browser_sessions.py`: manager lifecycle tests.
- `tests/unit/service/test_auth.py`: principal and browser-token authentication tests.
- `tests/integration/test_service_api.py`: browser-session endpoint and static delivery tests.
- `tests/unit/cli/test_client.py`: CLI request and launch URL tests.
- `tests/integration/test_web_package.py`: installed-package asset verification.

### Task 1: Bounded Browser Session Manager

**Files:**
- Create: `src/service/browser_sessions.py`
- Create: `tests/unit/service/test_browser_sessions.py`

**Interfaces:**
- Consumes: `src.core.ids.Clock.now() -> datetime`
- Produces: `BrowserSessionManager(profile_id: str, clock: Clock, *, bootstrap_ttl_seconds: int = 60, token_ttl_seconds: int = 43_200, max_grants: int = 32, max_tokens: int = 32)`
- Produces: `BrowserSessionManager.issue_bootstrap() -> str`
- Produces: `BrowserSessionManager.exchange(grant: str, *, origin: str | None, port: int) -> tuple[str, datetime]`
- Produces: `BrowserSessionManager.authorize(token: str) -> datetime | None`
- Produces: `BrowserSessionManager.revoke(token: str) -> None`

- [ ] **Step 1: Write failing lifecycle and boundary tests**

Add tests named `test_bootstrap_is_single_use_and_expires_after_60_seconds`, `test_browser_token_expires_at_absolute_12_hour_deadline`, `test_browser_session_storage_evicts_oldest_unused_entries`, `test_exchange_requires_exact_loopback_origin`, and `test_errors_never_echo_grants_or_tokens`. Assert 32 random bytes after URL-safe decoding, exact expiry boundaries, caps of 32, constant generic exceptions, and acceptance of only `http://127.0.0.1:<port>`.

- [ ] **Step 2: Run the tests and verify the missing module failure**

Run: `uv run --locked python -m pytest tests/unit/service/test_browser_sessions.py -q`

Expected: FAIL because `src.service.browser_sessions` does not exist.

- [ ] **Step 3: Implement the manager with immutable records and bounded ordered maps**

Use dataclasses for internal grant/token records, `secrets.token_urlsafe(32)`, UTC-aware deadlines from the injected clock, atomic consume-before-issue semantics, and oldest-entry eviction. `authorize()` returns the exact expiry for a valid browser token and `None` for an unknown/expired token without revealing why.

- [ ] **Step 4: Run the focused tests**

Run: `uv run --locked python -m pytest tests/unit/service/test_browser_sessions.py -q`

Expected: PASS.

- [ ] **Step 5: Commit**

```powershell
git add src/service/browser_sessions.py tests/unit/service/test_browser_sessions.py
git commit -m "feat(service): add bounded browser sessions"
```

### Task 2: Authentication Principals and Browser Session API

**Files:**
- Modify: `src/service/auth.py`
- Modify: `src/service/api.py`
- Modify: `src/service/sse.py`
- Modify: `tests/unit/service/test_auth.py`
- Modify: `tests/integration/test_service_api.py`

**Interfaces:**
- Consumes: Task 1 `BrowserSessionManager`
- Produces: `CredentialKind(StrEnum)` with `KEYRING` and `BROWSER`
- Produces: `AuthenticatedPrincipal(profile_id: str, kind: CredentialKind, expires_at: datetime | None)`
- Changes: `LocalAuthenticator(token: str, *, port: int, profile_id: str = "default", browser_sessions: BrowserSessionManager | None = None)`
- Changes: `LocalAuthenticator.authorize(authorization: str | None, origin: str | None) -> AuthenticatedPrincipal`
- Changes: `create_app(..., browser_sessions: BrowserSessionManager | None = None, web_root: Path | None = None) -> FastAPI`
- Produces: `POST /v1/browser-sessions`, `POST /v1/browser-sessions/exchange`, `DELETE /v1/browser-sessions/current`

- [ ] **Step 1: Extend authentication tests with principal assertions**

Update `test_local_auth_checks_bearer_and_origin` to assert a `KEYRING` principal, then add `test_local_auth_accepts_valid_browser_token_and_exposes_expiry`, `test_local_auth_rejects_expired_browser_token`, and `test_only_keyring_principal_can_issue_bootstrap`. Preserve the existing constant-time comparison assertion for the long-lived token.

- [ ] **Step 2: Add failing API contract tests**

In `tests/integration/test_service_api.py`, add a scenario that issues a grant with the keyring token, exchanges it once from the exact origin, uses the browser token on `/v1/sessions`, revokes it, and receives `401` afterward. Assert grant replay, missing/foreign origin, browser-token grant creation, and malformed JSON all fail without echoing credentials.

- [ ] **Step 3: Run the focused tests and verify failure**

Run: `uv run --locked python -m pytest tests/unit/service/test_auth.py tests/integration/test_service_api.py -q`

Expected: FAIL because principals and browser-session routes do not exist.

- [ ] **Step 4: Implement principal-returning authentication**

Keep `_validate_token()` and `hmac.compare_digest()` for the keyring credential. Check the browser-session manager only after header format and exact origin validation. Attach the returned principal to the request dependency; never place raw tokens on `request.state`.

- [ ] **Step 5: Implement the three browser-session routes**

Put grant creation and revocation on the authenticated router. Require `CredentialKind.KEYRING` for creation. Keep exchange outside that router but require a bounded strict JSON body and the exact configured `Origin`. Return `{ "launch_url": "http://127.0.0.1:<port>/#bootstrap=<grant>" }` from creation and `{ "token": ..., "expires_at": ... }` from exchange with `Cache-Control: no-store`.

- [ ] **Step 6: Bound authenticated streaming by credential expiry**

Make the auth dependency expose `expires_at` to the SSE handler without exposing the bearer value. Add an optional absolute deadline to `event_stream(...)`; a browser-authenticated stream ends no later than that deadline while a keyring-authenticated CLI stream retains current behavior.

- [ ] **Step 7: Run the focused tests**

Run: `uv run --locked python -m pytest tests/unit/service/test_auth.py tests/integration/test_service_api.py -q`

Expected: PASS, including the test where an active browser SSE stream ends at token expiry.

- [ ] **Step 8: Commit**

```powershell
git add src/service/auth.py src/service/api.py src/service/sse.py tests/unit/service/test_auth.py tests/integration/test_service_api.py
git commit -m "feat(service): expose browser authentication flow"
```

### Task 3: `harness web` Launch Command

**Files:**
- Modify: `src/cli/client.py`
- Modify: `src/cli/main.py`
- Modify: `tests/unit/cli/test_client.py`
- Modify: `docs/local-agent.md`

**Interfaces:**
- Consumes: `POST /v1/browser-sessions`
- Produces: `LocalApiClient.create_browser_session() -> dict[str, Any]`
- Produces: Typer command `web(ctx: typer.Context) -> None`

- [ ] **Step 1: Add failing client and command tests**

Assert `create_browser_session()` sends the long-lived Bearer header and receives an exact `http://127.0.0.1:<port>/#bootstrap=...` URL. Patch `webbrowser.open` in the CLI test and assert `harness web` opens exactly once, never prints the URL fragment, and emits the existing generic recovery text when the service is unreachable.

- [ ] **Step 2: Run the focused tests and verify failure**

Run: `uv run --locked python -m pytest tests/unit/cli/test_client.py -q`

Expected: FAIL because the client method and command do not exist.

- [ ] **Step 3: Implement the client method and command**

Use Python's standard `webbrowser` module. `harness web` must use `_client(ctx)`, validate that the returned scheme/host/port/fragment match local configuration, call `webbrowser.open(..., new=2)`, and print only `Opened the local Harness UI.`. It must not start `harness serve` or log the launch URL.

- [ ] **Step 4: Update CLI help and local guide**

Add `web` to the help assertion and document the two-terminal workflow: `harness serve`, then `harness web`. State that browser sessions are tab-scoped, last at most 12 hours, and disappear on service restart or explicit sign-out.

- [ ] **Step 5: Run CLI tests**

Run: `uv run --locked python -m pytest tests/unit/cli/test_client.py -q`

Expected: PASS.

- [ ] **Step 6: Commit**

```powershell
git add src/cli/client.py src/cli/main.py tests/unit/cli/test_client.py docs/local-agent.md
git commit -m "feat(cli): open authenticated local web UI"
```

### Task 4: Typed React Bootstrap Shell

**Files:**
- Create: `web/package.json`
- Create: `web/package-lock.json`
- Create: `web/tsconfig.json`
- Create: `web/vite.config.ts`
- Create: `web/vitest.config.ts`
- Create: `web/index.html`
- Create: `web/src/main.tsx`
- Create: `web/src/app/App.tsx`
- Create: `web/src/app/app.css`
- Create: `web/src/api/client.ts`
- Create: `web/src/api/schema.ts`
- Create: `web/src/auth/browserSession.ts`
- Create: `web/src/auth/browserSession.test.ts`
- Create: `web/src/app/App.test.tsx`
- Create: `web/src/test/setup.ts`

**Interfaces:**
- Consumes: `POST /v1/browser-sessions/exchange`, `DELETE /v1/browser-sessions/current`, `GET /v1/health`
- Produces: `exchangeBootstrap(fragment: string, fetcher?: typeof fetch) -> Promise<BrowserSession>`
- Produces: `BrowserSession = { token: string; expiresAt: string }`
- Produces: `ApiClient` with `request<T>(method: string, path: string, options?: RequestInit) -> Promise<T>`

- [ ] **Step 1: Create the pinned frontend toolchain with a failing bootstrap test**

Use exact npm versions and scripts `test`, `typecheck`, `lint`, and `build`. Add tests proving the bootstrap value is read only from `location.hash`, the exchange request contains no URL query credential, the fragment is cleared with `history.replaceState`, and the returned token goes only to `sessionStorage`.

- [ ] **Step 2: Install from the lockfile and run the failing test**

Run: `npm --prefix web ci && npm --prefix web test -- --run`

Expected: FAIL because `exchangeBootstrap` is not implemented.

- [ ] **Step 3: Implement strict decoding and browser-session lifecycle**

Use a small runtime decoder in `schema.ts`; reject extra/missing fields and invalid expiry strings. `ApiClient` injects `Authorization: Bearer`, sends `Origin` naturally, uses `cache: "no-store"`, and maps the stable API error envelope to a typed `ApiError`. On `401`, clear only Harness browser-session keys and enter the recovery state.

- [ ] **Step 4: Implement the bootstrap/recovery shell**

Render one of four states: exchanging grant, authenticated shell, `Open with harness web`, or service unavailable. Add `Sign out this tab`, which calls revoke before clearing storage; failure still clears local storage and reports that server-side expiry remains authoritative.

- [ ] **Step 5: Run frontend unit and type checks**

Run: `npm --prefix web test -- --run && npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run build`

Expected: all commands exit 0 and Vite emits `web/dist/index.html` plus hashed assets.

- [ ] **Step 6: Commit**

```powershell
git add web
git commit -m "feat(web): add authenticated React shell"
```

### Task 5: Same-Origin Static Delivery, Packaging, and CI

**Files:**
- Create: `src/service/web.py`
- Create: `tests/integration/test_web_package.py`
- Modify: `src/service/api.py`
- Modify: `pyproject.toml`
- Modify: `.github/workflows/ci.yml`
- Modify: `.gitignore`
- Test: `tests/integration/test_service_api.py`

**Interfaces:**
- Consumes: Vite `web/dist/`
- Produces: `mount_web_ui(app: FastAPI, *, root: Path) -> None`
- Produces: known UI routes `/`, `/tasks`, `/permissions`, `/audit`, `/archived`

- [ ] **Step 1: Add failing static-route security tests**

Create a temporary fake asset root and assert the HTML shell uses `Cache-Control: no-store`; hashed assets use immutable caching; all responses set CSP, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and frame denial. Assert `/v1/unknown`, `/artifacts/...`, missing assets, path traversal, and unknown top-level routes remain `404` rather than returning the SPA.

- [ ] **Step 2: Run the API tests and verify failure**

Run: `uv run --locked python -m pytest tests/integration/test_service_api.py -q`

Expected: FAIL because `mount_web_ui` does not exist.

- [ ] **Step 3: Implement static delivery after API route registration**

Resolve files under a pinned root, reject links and traversal, serve only manifest-known hashed assets, and register explicit UI fallback routes. Use a CSP compatible with Vite production output and no inline executable script. `create_app()` uses packaged assets by default and accepts `web_root` only for tests/development composition.

- [ ] **Step 4: Add wheel-content and clean-build tests**

Build the frontend, build a wheel, inspect the archive, and assert it contains `src/service/web_dist/index.html` and every manifest asset. Install the wheel into an isolated test environment and verify `importlib.resources` can open the shell.

- [ ] **Step 5: Wire deterministic frontend CI**

Use `actions/setup-node` with Node.js 24 and npm cache, run `npm ci`, frontend tests/typecheck/lint/build, then the existing uv checks. Add the package test after wheel build. Ignore `web/dist/` only if the chosen build hook produces it during packaging; otherwise commit deterministic output and document the refresh command.

- [ ] **Step 6: Run full foundation verification**

Run:

```powershell
npm --prefix web ci
npm --prefix web test -- --run
npm --prefix web run typecheck
npm --prefix web run lint
npm --prefix web run build
uv run --locked ruff check .
uv run --locked mypy src
uv run --locked python -m pytest
```

Expected: every command exits 0 with zero test failures.

- [ ] **Step 7: Commit**

```powershell
git add src/service/web.py src/service/api.py tests/integration/test_service_api.py tests/integration/test_web_package.py pyproject.toml .github/workflows/ci.yml .gitignore
git commit -m "feat(web): package local UI with service"
```

## Foundation Completion Gate

- [ ] `harness serve` plus `harness web` opens the packaged authenticated shell from a clean install.
- [ ] The fragment is cleared before application data loads and does not appear in server request capture.
- [ ] Revocation, expiry, restart, replay, and foreign-origin tests pass.
- [ ] No user-data endpoint succeeds without a valid Bearer token.
- [ ] CLI-only workflows remain green.
- [ ] Request a focused review of browser authentication, static fallback precedence, and package contents before starting the conversation workbench plan.
