# Codex-style Desktop Workflow Redesign

## Intent

Make Harness's Electron desktop app work like a project-oriented coding assistant. The previous redesign changed spacing and columns but left sessions global, omitted session management, and rendered execution as sparse status text. This design addresses those workflow gaps. It applies to the Electron renderer and its supporting local service; it does not introduce a web UI.

## Reference audit and scope decisions

This design considers the full local coding workflow rather than only the four examples in the request. OpenAI describes the Codex app as organizing parallel agent threads by project, showing changes and comments in the thread, preserving existing history, and supporting worktrees. Claude Code Desktop documents project folders per session, search/group/sort, rename, archive, split/new-window sessions, worktrees, visual diff review, notifications, and permission modes. Sources: [Codex app announcement](https://openai.com/index/introducing-the-codex-app/) and [Claude Code Desktop guide](https://code.claude.com/docs/en/desktop). These are reference patterns, not claims that Harness already implements them.

| Workflow need | Current Harness | This iteration | Later / reason |
| --- | --- | --- | --- |
| Project and session navigation | Flat list; projects globally authorized | Project groups, project-aware creation, per-project recent list | — |
| Find and organize sessions | No search, pin, sort, or archive UI | Server-backed search across all sessions, active/archived filter, recent/title sort, pin, rename, archive/restore | — |
| Parallel tasks | Multiple sessions exist, but only selected status is visible | Status badges across sessions, fast switching, keyboard shortcuts, safe concurrency across distinct projects | Same-project parallel runs need isolated worktrees; split view and extra windows need session-window state design |
| Execution and approval | Current status and grouped tool text | Live step cards, expandable details, approval and recovery in-line | — |
| Review code changes | Tool summaries but no dedicated Git diff UI | Bounded read-only **Project changes** view for Git projects | Per-thread diffs need isolated worktrees; stage/commit/PR actions need a separate safe Git workflow |
| Result artifacts | Names and byte counts only | Open/download available artifacts and link them from result cards | Rich format previews depend on artifact type support |
| Completion awareness | No background notification | Session badge and native completion/approval notification when window is unfocused | — |
| Work isolation | All authorized workspace tools offered to every session | Bind new sessions to one project and enforce workspace-tool scope | Per-session Git worktrees need lifecycle and cleanup semantics |
| Quick actions | Mouse-driven sidebar | New conversation, search, next/previous session, and sidebar toggle shortcuts | Full command palette may follow once actions stabilize |
| Compose with code context | Plain text prompt only | Clearly show project and model next to the composer; preserve drafts and Enter/Shift+Enter behavior | File `@` mentions, attachments, and slash commands need explicit input and context APIs |
| Session branching and sharing | No fork/export contract | Start another conversation in the same project from the session menu | Fork with copied context, export, and share require history/privacy contracts |
| In-app development surfaces | Conversation and inspector only | Project changes review and artifact access | Terminal/editor/browser preview panes need separate process and permission boundaries |

Do not clone Codex branding or expose controls with no working backend. The immediate scope is deliberately broader than a visual refresh: it covers finding, creating, organizing, executing, reviewing, and returning to local sessions. Automations, cloud sessions, MCP account management, full editor/terminal panes, and multi-agent orchestration are out of this iteration because Harness has no equivalent lifecycle or product contract yet.

## Goals and constraints

- Each new desktop conversation belongs to one authorized project folder, and the sidebar groups conversations by project.
- Project-bound conversations offer and execute only that project's local workspace tools. Model settings and explicitly global capabilities remain global.
- Users can find, sort, pin, rename, archive, and restore conversations. There is no permanent-delete action in this iteration.
- The conversation shows the current run, steps, tool outcomes, approvals, failures, and results as a readable chronological activity stream, using only data the service actually exposes.
- Git projects expose a bounded read-only changes review pane; finished runs surface their artifacts and notify the user when attention is needed away from the window.
- Keep the existing local session security, approval behavior, draft preservation, dark/light/system themes, and Windows installer packaging.
- Start implementation on a new branch from the latest local `main`. Preserve old conversations and their data.

## Chosen approach

Use durable project membership in the local service and build the desktop UI from that source of truth. The user's direction was to match the Codex desktop project workflow. A UI-only grouping map was rejected because it can disagree with the session's actual tool access after restart or in another window. A purely visual activity redesign was rejected because the current renderer waits until a run settles before refreshing its projection.

## Window and navigation

On Windows and Linux, auto-hide the Electron `File / Edit / View` application menu instead of dedicating a permanent row to it. `Alt` reveals it when needed. Keep File's settings/reconnect/close actions, Edit's clipboard and undo shortcuts, and View's zoom shortcuts. On macOS, keep the native system menu. Make everyday project and settings actions available in the app UI.

The normal desktop window has a fixed-width project/session sidebar and a flexible conversation pane. The run inspector is secondary and opens on demand. At narrow widths, the sidebar and inspector become focus-managed overlays. The top bar contains the Harness identity, active project, model, and compact settings controls.

```text
┌──────────────────────────────────────────────────────────────────────────────┐
│ Harness                    Project: harness    Model: …       Settings  ⋯    │
├──────────────────────┬───────────────────────────────────────────────────────┤
│ + New conversation   │ Project / Conversation title          Run state  ⋯    │
│                      ├───────────────────────────────────────────────────────┤
│ Search conversations │                                                       │
│ Active · Recent  ▾   │                                                       │
│ ▾ harness            │ You: Please update the desktop workflow…             │
│   ★ Desktop redesign │                                                       │
│   ● Fix model setup  │ Harness                                                │
│ ▸ another-project    │  ● Reading files                      Done           │
│ ▾ Unassigned         │  ● Editing workbench                   Running        │
│   Older conversation │    View details ▾                                      │
│                      │  □ Approval needed: apply_patch  [Approve] [Deny]    │
│ [Archived]           │  ✓ Finished · View results · Project changes         │
│                      ├───────────────────────────────────────────────────────┤
│                      │ Message Harness…                         [Send]       │
└──────────────────────┴───────────────────────────────────────────────────────┘
```

The sidebar lists authorized projects in a stable order, with conversations ordered by recent activity inside each section by default. Project headings can collapse and reopen; that preference survives relaunch. A project heading offers a new conversation in that project. The global new-conversation button opens a project picker if more than one project is configured. If there are no projects, it leads to the existing project-folder settings flow. Server-backed search matches titles across the full active or archived collection, including records not yet loaded into the sidebar; matching project names also surface their conversations. Filters select active or archived sessions. Sort offers recent activity or title. Cursor pagination continues through all results. Pinned sessions stay above the normal list within their own project; pinning does not change project membership.

Existing conversations without a project remain in **Unassigned**. They retain their previous global behavior and history; the UI makes that scope explicit. If a formerly bound project is removed from authorized folders, its conversations appear under **Unavailable project** with their history intact. New submissions are blocked until the folder is authorized again. This prevents a stale label from claiming that file access is available. No automatic reassignment of old conversations occurs.

## Conversation management

Each conversation row has a contextual menu with **Pin/Unpin**, **Rename**, **New conversation in this project**, and **Archive**; the title bar also supports rename. An unassigned legacy conversation offers **Assign project** while idle, with a clear notice that prior history stays as-is and future workspace tools become scoped to the selected project. The service does not silently move conversations between projects. Rename opens a small inline editor with Enter to save, Escape to cancel, server validation, and a clear error on failure. Automatic first-message titles still work until the user provides a title; later submissions never overwrite an explicit rename. Archive uses the existing service archive endpoint and removes the row from the active list. The archive view lists archived conversations and offers **Restore**. Archiving an active run is refused with a clear message, retaining the row. Selected-session fallback follows the next recent conversation in the same project, then the most recent active conversation anywhere, or the empty state. An active run, waiting approval, failure, and finished result have distinguishable text badges in the list. Keyboard shortcuts cover new conversation, focus search, next/previous conversation, and sidebar toggle; each action remains available by mouse and assistive technology.

## Project data and execution scope

Add nullable `workspace_id` and a pin flag to durable session metadata with a forward database migration. The service validates a non-null project ID against current authorized workspace grants at creation or when assigning a legacy conversation. Existing records migrate to null. The session response includes the project ID and pin state. Existing clients that create sessions without a project continue to work and create unassigned sessions; the Electron UI always sends one for new project conversations. Add bounded title-update, pin-update, and one-time legacy project-assignment endpoints and keep archive/restore endpoints. Session title and project association are never inferred from the path text shown in the UI. List APIs support bounded server-side title search, project/filter/sort behavior, and cursor pagination across the entire active or archived collection.

For bound sessions, construct model tool context from the selected workspace's local tool specs and enforce the same workspace ID at tool execution. A forged or stale tool call cannot access another granted project. Docker tools tied to another workspace are excluded. Project-independent capabilities keep their existing policy and approval checks. An unassigned legacy session preserves current behavior. The service refuses a new submission for a bound project that is no longer granted. This changes local service behavior only as needed to make Electron project membership real.

Sessions in one project still share its physical checkout in this iteration. The service permits only one active run per project checkout at a time and reports a clear busy state to another session in that project; runs in different projects may proceed concurrently. Because legacy unassigned sessions can access every granted project, an active legacy run blocks conflicting project runs until it finishes, and a legacy run cannot start while a project run is active. This avoids silent simultaneous edits until per-session worktrees exist. The UI labels this shared-checkout rule near the project and never describes this as independent thread isolation.

## Execution activity

Keep the conversation as one chronological reading surface. User messages, assistant messages, completed tool batches, and the current live run appear in sequence. Each tool activity card shows a safe action name, a human-readable status, available bounded summary, and artifact count. It can expand for details; long output stays bounded and scrollable. The current step shows pending/running/approval states, and an approval card keeps the existing preview and decision buttons. The final result card shows completion or a recoverable failure and links to available artifacts or the inspector. The inspector remains available for detailed run metadata and cancellation.

Use the existing run event stream to refresh the current run projection during execution, not only after the stream settles. Debounce projection reads, ignore stale run IDs and non-increasing journal versions, and refresh the timeline when completed steps become durable. Do not duplicate a tool batch once it appears in history. If event streaming stops, show the current reconnect notice without pretending that steps are still live. Do not show raw provider errors, unbounded tool output, or invented file diffs when the API has only summaries and artifact metadata.

## Code review, results, and notifications

For a project backed by Git, provide a dedicated read-only **Project changes** pane from a bounded service endpoint scoped to the session project. Show changed paths, status, and a selected file's unified diff with truncation clearly marked. Exclude untracked file contents unless the user explicitly opens a safe preview. Validate paths through the existing workspace path rules, cap output size and file count, and never let a requested path escape the selected project. For a non-Git folder, show a short explanation rather than an empty pane. This reviews the project's current shared checkout; it does not attribute every change to the selected conversation or run. No automatic staging, commit, reset, or checkout is implied.

Result cards link to artifact metadata and the existing authenticated artifact download route. Open only supported safe previews in the app; offer download for other types. Keep approval previews bounded and all unsafe operations behind the current permission checks.

Show background session state in the sidebar. When a run finishes or needs approval while the window is unfocused, send a native notification through the Electron main process with a bounded, non-sensitive title and session label. Clicking it focuses that session. No notification is sent for an already visible focused session, and the user can turn notifications off in preferences. Avoid running a separate stream for every historical session; use a bounded service event subscription or polling strategy for active runs.

## Follow-on capabilities considered

The next meaningful milestone is per-session Git worktrees. It requires worktree creation before the first task, a durable branch and checkout identity, permissions for the isolated path, and explicit handling for dirty changes during archive or cleanup. Once that exists, change review can truthfully attribute diffs to one conversation and multiple conversations in one project can run concurrently. Split view and new windows then need independent selected-session and focus state. Git stage/commit/PR, file mentions and attachments, side questions, terminal/editor/browser panes, and automations should be planned against those lifecycle contracts. None appears as a dead button in this iteration.

## Validation

- Service tests: migration preserves old sessions, project validation, title and pin persistence, archived listing/restoration, full-collection search and pagination, project-scoped tool catalogue and execution rejection, same-checkout concurrency, removed-project behavior, bounded diff reads.
- Renderer tests: project grouping/picker, search/filter/sort/pin, session rename/archive/restore, fallback selection, empty/legacy/unavailable states, live-to-historical activity handoff, approval and failure cards, diff and artifact states, narrow overlay keyboard behavior.
- Electron tests: hidden menu remains keyboard accessible; File/Edit/View actions and shortcuts remain usable; notifications fire only for background attention events.
- Run the project quality gates, rebuild the checked-in desktop assets, and verify the Windows installer workflow. Inspect the Electron layout at normal and narrow window widths where a native desktop is available.

## Builder decisions left open

The implementation may choose the internal API names, migration mechanics, icon assets, and exact spacing. It must preserve the behavior and states above. The next step after approval is a Superpowers implementation plan; no product code changes precede that approval.
