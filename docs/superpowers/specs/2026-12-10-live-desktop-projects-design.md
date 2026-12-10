# Live desktop project management

## Intent

The desktop **Projects** action must manage authorized local folders without closing the workbench or restarting the local service. Choosing an existing project is immediate. Adding or removing a folder updates the project list and tool scope while preserving drafts, sessions, and active runs. This changes only the Electron desktop workflow; ordinary service clients cannot grant folders.

## User flow

- **Projects** opens an in-window panel listing each authorized folder, its path, and actions to start a conversation or remove it. The session sidebar also offers **Add project…** beside its project picker. The top bar remains a label for the selected conversation's bound project; selecting a project for a new conversation never silently rebinds an existing one.
- **Add project…** opens the OS folder picker from Electron's main process. Cancel leaves the window untouched. After a folder is chosen, a native confirmation names the exact path and explains local file tool access. On success, the new project appears in the panel and sidebar, and the user may start a conversation there. Add failure appears in the panel without losing drafts.
- Duplicate folders select the existing project, rather than creating another identity. Existing legacy conversations remain unassigned until the user explicitly assigns them. A removed project's conversations remain readable under **Unavailable projects** and cannot submit tasks until that same folder is granted again.
- **Remove** requires confirmation and refuses a project with an active run or pending approval. An active legacy unassigned run also blocks removal because it can access every project. Successful removal revokes project-specific remembered permissions. A restored grant to the same canonical path uses the same stable ID but does not restore revoked permissions.
- Model and provider settings keep their existing settings entry; the everyday **Projects** action no longer opens Tk settings or exits Electron. Advanced settings may retain their existing restart behavior until they are redesigned separately.

## Service and security

- Desktop-only POST and DELETE project endpoints require a desktop session **and** a private native-control secret shared between the Python desktop host and Electron main over startup stdin, never exposed to the renderer. Electron main performs the authenticated request only after its own folder picker or removal confirmation. The IPC handler accepts no caller-supplied path for adding a project; it checks the caller is the trusted workbench frame and only contacts the fixed loopback origin. The Python host never logs the secret or selected path.
- Canonicalize and validate each folder with `WorkspaceConfig` and `WorkspacePaths`, reject symlinks, protected service paths, duplicates by canonical identity, and missing directories. Persist grants in `control.db` using the existing profile-scoped workspace grants. A profile-scoped retained path-to-ID record preserves the original ID of removed folders, including old human-assigned IDs, so regranting a path restores its conversations. Validation and tool construction precede the database write. A failed write leaves the in-memory registry unchanged. An immutable registry snapshot is published only after persistence succeeds, under one update lock.
- The registry is the source of truth for `/v1/context`, session creation/assignment, submission eligibility, request tool specs, tool routing, project change inspection, and available-project UI refresh. Additions are visible to new submissions immediately. A project-bound active run keeps its own project's tool identity and cannot see another project. An active legacy unassigned run blocks adding or removing projects until it finishes, because its global tool set cannot safely change mid-run. Active runs bound to other projects continue normally.
- Tool names must remain valid when a second project is added. New model contexts use stable project-qualified names. Legacy unqualified tool names use real compatibility catalog entries (the local gateway validates exact tool names), routed using the durable tool-call workspace ID, the session binding, and current grant checks. A stale or forged tool call cannot jump to a different project. Existing approvals and recovered runs keep their original scope.
- Removal first checks all nonterminal runs and reservations, then persists the new grants and revokes project-specific permission rules in one SQLite transaction, and publishes a snapshot without the project. Submission authorization and reservation move under the same update lock; dispatch checks the live registry so no removed project tool can start after revocation. Newly added/removed projects do not require an Electron or service restart.

## Verification

- Service tests cover add, duplicate, invalid/symlink/protected folder, database failure, restart persistence, new session tool visibility, other-project isolation, legacy tool aliases, active-run add/remove behavior, approval state, and removal/regrant permission semantics.
- API tests cover desktop credential and native secret requirements, payload bounds, profile isolation, context refresh, and errors.
- Electron and renderer tests cover native picker cancel/confirmation/error, no window exit, project panel keyboard and focus behavior, add and removal refresh, and preserving the selected conversation and unsent draft.
- Windows installer CI builds and smoke-checks the packaged app. The checked-in renderer bundle matches a fresh production build byte for byte.

## Approaches considered

- **Keep the window while restarting the backend:** smaller service change, but interrupts or delays active runs and reconnects the workbench. It fails the approved uninterrupted-work goal.
- **Live project registry (chosen):** updates grants and project tools in place, preserves active work, and requires explicit compatibility handling for legacy tool names.
