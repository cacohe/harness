# Local Personal Web UI Design

## Intent

Add a daily-usable browser interface to the single-machine Harness service without duplicating
runtime state machines, weakening the existing permission boundary, or turning the service into a
public web application. The interface is for one person using one Windows machine. It should make
resuming work, understanding an active run, answering approval requests, and retrieving artifacts
faster than the CLI while preserving the CLI as a complete fallback.

The selected information architecture is a conversation workbench: sessions on the left, the
conversation in the center, and a collapsible run-context panel on the right. Opening the UI resumes
the newest non-archived session, except that an active or approval-blocked session takes priority.

## Goals

- Provide one-command, browser-based access to the existing local agent service.
- Make session creation, resume, archive, and restore straightforward.
- Render durable conversation history and current run state without presenting uncommitted model
  transport output as durable output.
- Surface tool approvals prominently with the same `once`, `session`, and `always` semantics as the
  CLI.
- Follow active runs through authenticated SSE with reconnect and reconciliation against the Run
  API.
- Preview and save bounded artifacts while verifying the server-provided metadata.
- Expose tasks, permission rules, and redacted audit records as secondary views.
- Package production assets with the Python distribution and serve them from the same loopback
  origin as the API.
- Preserve keyboard access, visible focus, reduced-motion behavior, and useful narrow-window
  behavior.

## Non-goals

- Public-network deployment, reverse-proxy support, remote access, or multi-user authentication.
- A registration flow, accounts, teams, roles, or sharing.
- Long-term memory, Web tools, MCP management, model routing, cost controls, or capabilities not yet
  implemented by the service.
- A desktop shell, system tray, service autostart, or automatic background service installation.
- Token-delta streaming. The UI displays committed state and final output only.
- Mobile-first design. Narrow windows remain functional, but desktop browsers are the primary target.
- Replacing or reducing the CLI surface.

## Anti-goals

- Do not store the long-lived keyring credential in browser storage, HTML, JavaScript bundles, URLs,
  logs, or control databases.
- Do not put bearer credentials in query parameters or send URL fragments to the server.
- Do not use cookies to bypass the existing explicit Bearer authorization boundary.
- Do not implement run transitions, permission matching, or remembered-rule construction in the
  browser.
- Do not optimistically present a tool side effect, approval, cancellation, or archive operation as
  committed before the API confirms it.
- Do not expose raw tool arguments, patch bodies, environment variables, secrets, or unredacted
  command argv in structured browser projections. User-authored messages, committed assistant text,
  failure text already intended for the user, and artifact content remain user-visible content; the
  UI must not claim that free text is secret-scanned or sanitized.
- Do not make a service reachable beyond `127.0.0.1` for the sake of UI convenience.

## Existing Foundation and Required Gaps

The current service already provides authenticated `/v1` endpoints for sessions, current runs,
tasks, approvals, cancellation, artifacts, permission rules, audit records, and committed SSE state
events. It already binds to `127.0.0.1`, rejects unexpected origins, stores the long-lived token in
Windows Credential Manager, and keeps policy decisions on the server.

The UI requires three bounded additions:

1. A browser-session bootstrap flow because browser JavaScript cannot read Windows Credential
   Manager.
2. A paginated conversation timeline projection because the current API exposes run projections but
   not a session transcript suitable for rendering.
3. Static asset and SPA fallback routes on the same FastAPI origin.

These additions remain outside Core. They adapt existing service and journal capabilities without
changing execution semantics.

## Approaches Considered

### Selected: bundled React and TypeScript SPA

Use React and TypeScript with Vite for development and production builds. FastAPI serves the built
assets from the same origin as `/v1`. This fits the stateful conversation workbench, authenticated
stream processing, reconnect behavior, approval interactions, and future UI growth. It adds a Node
build toolchain, but the installed runtime remains the existing Python service.

### Rejected: FastAPI templates with HTMX

This minimizes the frontend toolchain, but conversation state, three-pane coordination, SSE
reconciliation, approval dialogs, and client-side artifact handling would accumulate bespoke
imperative code. The smaller initial setup does not offset the long-term interaction complexity.

### Rejected: separately served frontend

A standalone frontend development server is useful during development, but requiring a second
production process adds avoidable startup, port, CORS, origin, and authentication complexity for a
single-machine daily tool. Production uses a single FastAPI origin.

## Primary User Flow

1. The user starts the service with `harness serve`.
2. The user runs `harness web`.
3. The CLI authenticates with the long-lived keyring token and asks the service for a single-use
   browser bootstrap grant.
4. The CLI opens `http://127.0.0.1:<port>/#bootstrap=<grant>` in the default browser. The fragment is
   never included in the HTTP request.
5. The SPA exchanges the grant for an in-memory browser bearer token, clears the fragment with
   `history.replaceState`, and places the bearer token in `sessionStorage` for the current tab only.
6. The SPA loads sessions and tasks. It selects an active or approval-blocked session first;
   otherwise it selects the newest non-archived session. If no session exists, it presents a focused
   new-session empty state.
7. The SPA loads the selected session's newest timeline page and current run, then follows committed
   run events when necessary.
8. A normal new tab has no credential and must be opened through `harness web`. Browser session
   restore may restore `sessionStorage`; such a restored tab may resume only until the server-side
   token expires, is revoked, or is lost on service restart.

The first release requires an already-running service. `harness web` reports a direct recovery
instruction when it cannot reach the service; it does not start or own a background process.

## Browser Authentication

### Grant creation

- Add authenticated `POST /v1/browser-sessions`.
- Only the existing long-lived keyring bearer token may call it.
- The service creates a cryptographically random, single-use bootstrap grant with a 60-second
  lifetime and returns only the fragment-bearing launch URL.
- Grants are held in bounded process memory, scoped to `profile_id`, and never persisted.
- Grant creation is rate- and count-bounded. Issuing a newer grant may evict the oldest unused grant
  once the configured cap is reached.

### Grant exchange

- Add unauthenticated `POST /v1/browser-sessions/exchange` outside the authenticated `/v1` router.
- It accepts the bootstrap grant in a bounded JSON body, requires the exact configured loopback
  `Origin`, and rejects absent, expired, previously used, malformed, or wrong-profile grants.
- A successful exchange atomically consumes the grant and returns a random browser bearer token.
- Browser bearer tokens live only in process memory, are scoped to the profile, expire after 12
  hours, and are lost on service restart. Expiry is an absolute deadline, not extended by activity.
- `LocalAuthenticator` accepts the long-lived keyring token and currently valid browser tokens using
  constant-time comparison after format validation.
- Authentication failures remain generic and never reveal whether a grant or token existed.
- Add authenticated `DELETE /v1/browser-sessions/current` for an explicit `Sign out this tab`
  action. Closing a tab is not treated as reliable revocation because browsers do not guarantee an
  unload request.
- Authenticated streaming is bounded by the browser token deadline. The SSE response ends no later
  than token expiry, after which reconnect receives `401` and the UI returns to the bootstrap state.

The HTML shell, hashed static assets, icon, and health endpoint may be fetched without a bearer
token. All user data and operations remain authenticated.

## Information Architecture

### Conversation workbench

```text
+----------------------+--------------------------------+----------------------+
| Sessions             | Conversation                   | Run context          |
| + New session        |                                | status / progress    |
| active / recent      | user and assistant messages    | pending approval     |
| archived entry point | committed tool summaries       | artifacts            |
|                      | inline approval card           | failure details      |
|                      |                                |                      |
|                      | composer                       | collapsible          |
+----------------------+--------------------------------+----------------------+
```

- The left pane is resizable within bounded widths and collapses to a drawer in narrow windows.
- The center pane owns the primary scroll position and composer.
- The right pane is open when a run is active, waiting for approval, failed, or has new artifacts;
  otherwise it remembers the user's collapsed preference.
- An approval appears both inline at the relevant conversation position and in the right pane. Both
  controls invoke the same server endpoint and reconcile to one committed result.
- Tasks, permissions, audit, archived sessions, and service status live in secondary routes. They do
  not compete with the conversation on the home screen.

### Default selection

The initial selection order is deterministic:

1. newest session whose current run is `waiting_approval`;
2. newest session with a non-terminal current run;
3. the browser's remembered session when it still exists and is non-archived;
4. newest non-archived session;
5. new-session empty state.

The browser remembers only presentation preferences and the last selected session ID. Server state
always wins if that session is archived, missing, or superseded by a session requiring attention.
After initial selection, attention in another session produces a persistent badge and notification
but never forces navigation away from the user's current work. The client discovers cross-session
attention through a bounded task refresh on window focus and at a modest background interval; a
cross-session streaming API is not part of the first release.

## Conversation Timeline API

Add authenticated `GET /v1/sessions/{session_id}/timeline` with bounded `limit` and opaque `before`
cursor parameters. It returns newest interactions in chronological display order plus `next_cursor`.
The service reads through the existing bounded conversation reader rather than calling
`load_session()` and materializing complete history.

Pagination uses the existing conversation reader's interaction boundary: one user or assistant
message is one interaction, while an assistant tool batch and its tool results remain one complete
interaction. A submission/run is not a pagination unit. The UI groups adjacent interactions with
the same run identity into a visual turn without changing the cursor semantics.

Each timeline interaction includes only a display-safe projection:

- stable interaction sequence range;
- `run_id` and `submission_id`;
- role and committed message text for message interactions;
- bounded tool-call summaries using a strict server-side allowlist and the existing redacted
  approval projection for tool-batch interactions;
- bounded tool-result summaries and artifact references attached to their owning tool batch.

Historical terminal status remains available through the existing point Run API when the UI opens a
run detail. It is not joined into every timeline page. A currently pending approval is anchored from
the current Run projection, not inferred from historical transcript rows.

The endpoint never returns raw command argv, environment data, patch content, or unbounded tool
results. Pagination remains interaction-aligned so tool results are not separated from their owning
assistant tool batch.

## Run State and SSE

- The browser uses `fetch()` and a `ReadableStream` SSE parser because native `EventSource` cannot
  attach the Authorization header.
- The client tracks the last committed event ID per active run and reconnects with `Last-Event-ID`.
- After every reconnect, stream completion, approval, cancellation, or network ambiguity, the client
  fetches the authoritative Run API projection.
- Duplicate events are harmless and ordered by event ID. The UI does not derive execution truth from
  event arrival alone.
- Cross-session task refresh is bounded and advisory. It identifies sessions requiring attention;
  the selected run's SSE and Run API remain the authoritative detailed state.
- Connection state is visible but quiet: `connected`, `reconnecting`, or `service unavailable`.
- There is no synthetic typing indicator based on model transport. An active committed run displays
  a neutral `working` state.

## Approval Experience

The approval card shows only server-provided safe fields: tool name, operation class, workspace,
relative resource or command family, and the requested approval scope. The browser never parses raw
tool arguments to invent an approval summary.

Actions are explicit:

- `Approve once`
- `Approve for this session`
- `Always approve this exact target`
- `Deny`

Remembered options are shown only when the server projection says they are valid. The destructive or
externally visible action remains pending while the request is in flight. A `409 run_conflict`
triggers projection refresh and an explanatory notice rather than a retry.

## Artifact Experience

- Text artifacts receive a bounded preview through the existing range endpoint.
- Metadata always shows name, media type, byte size, and digest.
- Browser save uses authenticated `fetch()`, verifies byte count and SHA-256 in the browser, then
  creates a local download only after verification.
- The first release limits browser saves to 64 MiB. Larger artifacts display the exact CLI command
  needed to save them safely.
- Binary artifacts are never rendered inline unless their media type is explicitly added to a safe
  allowlist in a later design.

## Visual Direction

The interface should feel like a calm instrument panel for long-running work, not a generic SaaS
dashboard or consumer chat clone.

### Tokens

- `workbench-canvas`: `#0D151B`
- `workbench-surface`: `#142129`
- `workbench-raised`: `#1A2A33`
- `workbench-line`: `#2C3F49`
- `workbench-text`: `#EDF3F5`
- `workbench-muted`: `#95A7AF`
- `state-attention`: `#F2B84B`
- `state-ready`: `#3DD6C3`
- `state-danger`: `#FF786F`

`Segoe UI Variable` is the primary face because this is a Windows-native personal tool and should
feel at home on the machine. `Cascadia Code` is reserved for commands, IDs, and exact technical
values, never generic labels. Text is left-aligned. Conversation content uses a readable maximum
line length while the surrounding workbench remains fluid.

The memorable visual element is the live run-context rail: status changes alter its compact edge
marker and reveal the relevant section. Other surfaces stay restrained. Borders encode pane and
state boundaries; cards are used only for discrete approval, artifact, and failure objects. Motion
is limited to user-triggered pane transitions and status reconciliation, with reduced-motion support.

This direction deliberately avoids the generic identical-card dashboard, decorative gradients,
all-caps metadata, and ornamental monospace labels. The dark palette is justified by long daily
sessions, but status colors are semantic and sparse rather than a single neon accent.

## Frontend Architecture

- Place the frontend in `web/` with its own `package.json`, lockfile, TypeScript configuration, Vite
  configuration, tests, and source tree.
- Use React, TypeScript, Vite, and a small explicit client-state layer built from React primitives.
  Do not add a broad application state framework for the first release.
- Centralize API calls, bearer injection, bounded JSON decoding, and error normalization in one
  typed client module.
- Keep server objects separate from view models. Runtime validation rejects malformed responses
  instead of rendering partial untrusted shapes.
- Use route-level code splitting only for secondary views if bundle size warrants it; avoid premature
  component-library adoption.
- Use semantic HTML and native controls first. Approval actions and error recovery must work by
  keyboard.
- Presentation preferences may use `localStorage`; credentials and user content may not.

## Static Asset Delivery and Packaging

- Vite emits content-hashed assets and a production manifest.
- The Python build includes the generated `src/service/web_dist/` directory as package data.
- FastAPI serves immutable hashed assets with long cache lifetimes, while `/` and the SPA fallback
  use `Cache-Control: no-store`.
- The fallback serves only known UI routes and must never intercept `/v1`, artifact downloads, or
  missing asset paths.
- Production HTML sets a restrictive Content Security Policy: same-origin scripts/styles/connect,
  no external frames, no object embedding, no base URI changes, and no inline executable script.
- Responses include `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and a frame
  denial policy.
- CI installs the pinned Node version, uses the frontend lockfile, runs frontend checks/tests/build,
  then verifies the Python package contains the built assets.

Generated assets are committed only if the repository chooses source-distribution installs without
a Node build step. The builder may choose the packaging mechanism, but CI must prove a clean checkout
can produce and package deterministic assets.

## Error Handling and Empty States

- Missing browser credentials show a single `Open with harness web` recovery instruction and no
  partial application data.
- Service restart invalidates browser tokens; the page clears local credentials and shows the same
  recovery instruction.
- Empty sessions invite the user to create a session and place focus in the composer.
- Network ambiguity never repeats a mutation automatically. The UI refreshes the authoritative
  projection and reports the resulting state.
- API errors preserve stable error codes for behavior while UI copy explains the next action in
  plain language.
- Corrupt or unexpected response shapes stop the affected surface, retain navigation, and recommend
  `harness doctor`; they are not silently coerced.

## Testing Strategy

### Python

- Unit tests for grant expiry, single use, bounded storage, token expiry, restart invalidation,
  constant-time validation path, exact origin checks, and generic error responses.
- API tests for browser grant creation/exchange, timeline pagination, safe projection, SPA fallback,
  cache headers, and CSP headers.
- Packaging tests that load static assets from the installed package rather than the source tree.

### Frontend

- Unit tests for API decoding, session selection order, run reconciliation, cursor pagination, SSE
  parsing, credential clearing, and error normalization.
- Component tests for approval states, session navigation, artifact metadata, keyboard focus, and
  empty/failure states.
- Accessibility checks for landmarks, labels, focus order, contrast-sensitive states, and reduced
  motion.
- Browser tests against an in-process fake service for bootstrap, resume, submit, reconnect,
  approval, cancel, archive/restore, permission revoke, and bounded artifact save.

### End to end

- A production-build test starts the real FastAPI app with fake model/tool ports, invokes the same
  flow as `harness web`, and completes one chat plus one approval.
- Security tests prove the fragment is absent from HTTP logs, grants cannot be replayed, tokens never
  enter `localStorage`, foreign origins fail, raw arguments stay absent, and SPA fallback does not
  shadow API or asset failures.

## Delivery Slices

1. Browser-session bootstrap, `harness web`, static shell, and packaging pipeline.
2. Session list, deterministic default selection, paginated timeline, and message submission.
3. Authenticated SSE, run context, reconnect, failure, and cancellation.
4. Approval UX with remembered scopes and conflict reconciliation.
5. Artifact preview/save, archived sessions, tasks, permissions, audit, and service status.
6. Accessibility, responsive behavior, end-to-end hardening, documentation, and release packaging.

Each slice must leave the CLI functional and must not weaken the existing API's authentication or
policy behavior.

## Acceptance Criteria

- With the service running, `harness web` opens an authenticated local UI without exposing the
  long-lived keyring credential.
- Refreshing the tab preserves the tab-scoped browser session. A normal new tab requires a new
  bootstrap; a browser-restored tab may continue only while the server-side token remains valid.
- Explicit sign-out revokes the browser token, and active SSE streams terminate no later than the
  token's absolute expiry.
- The UI selects a session needing attention before the most recently idle session.
- A user can create/resume/archive/restore a session, send a message, follow committed state, answer
  an approval, cancel a run, inspect results, and retrieve a bounded artifact without using the CLI.
- Reloading or reconnecting never loses a committed run and never duplicates a side effect.
- Permission and audit views expose only the existing redacted projections.
- The production service remains loopback-only and refuses foreign origins.
- The frontend is keyboard-operable, communicates focus and state without color alone, and respects
  reduced motion.
- Python and frontend unit, integration, browser, packaging, lint, type, and build checks pass from a
  clean checkout.

## Builder-owned Choices

The builder may select the exact frontend test runner, React query/cache helper if one proves
necessary, CSS organization technique, icon set, and package-data build hook. These choices must
remain small, pinned, offline-buildable in CI, and consistent with the security and visual constraints
above. They must not change the selected React/Vite/FastAPI architecture or introduce a second
production service.
