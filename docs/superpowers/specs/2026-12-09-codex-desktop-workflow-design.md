# Codex-style Desktop Workflow Redesign

## Intent

Make Harness's Electron desktop app work like a project-oriented coding assistant. The previous redesign changed spacing and columns but left sessions global, omitted session management, and rendered execution as sparse status text. This design addresses those workflow gaps. It applies to the Electron renderer and its supporting local service; it does not introduce a web UI.

## Goals and constraints

- Each new desktop conversation belongs to one authorized project folder, and the sidebar groups conversations by project.
- Project-bound conversations offer and execute only that project's local workspace tools. Model settings and explicitly global capabilities remain global.
- Users can rename conversations and remove them from the main list by archiving. An archive view allows restoration. There is no permanent-delete action in this iteration.
- The conversation shows the current run, steps, tool outcomes, approvals, failures, and results as a readable chronological activity stream, using only data the service actually exposes.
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
│ ▾ harness            │ You: Please update the desktop workflow…             │
│   Desktop redesign   │                                                       │
│   Fix model setup    │ Harness                                                │
│ ▸ another-project    │  ● Reading files                      Done           │
│ ▾ Unassigned         │  ● Editing workbench                   Running        │
│   Older conversation │    View details ▾                                      │
│                      │  □ Approval needed: apply_patch  [Approve] [Deny]    │
│ [Archived]           │  ✓ Finished · View results                           │
│                      ├───────────────────────────────────────────────────────┤
│                      │ Message Harness…                         [Send]       │
└──────────────────────┴───────────────────────────────────────────────────────┘
```

The sidebar lists authorized projects in a stable order, with conversations ordered by recent activity inside each section. Project headings can collapse and reopen; that preference survives relaunch. A project heading offers a new conversation in that project. The global new-conversation button opens a project picker if more than one project is configured. If there are no projects, it leads to the existing project-folder settings flow.

Existing conversations without a project remain in **Unassigned**. They retain their previous global behavior and history; the UI makes that scope explicit. If a formerly bound project is removed from authorized folders, its conversations appear under **Unavailable project** with their history intact. New submissions are blocked until the folder is authorized again. This prevents a stale label from claiming that file access is available. No automatic reassignment of old conversations occurs.

## Conversation management

Each conversation row has a contextual menu with **Rename** and **Archive**. Rename opens a small inline editor with Enter to save, Escape to cancel, server validation, and a clear error on failure. Automatic first-message titles still work until the user provides a title; later submissions never overwrite an explicit rename. Archive uses the existing service archive endpoint and removes the row from the active list. The archive view lists archived conversations and offers **Restore**. Archiving an active run is refused with a clear message, retaining the row. Selected-session fallback follows the next recent conversation in the same project, then the most recent active conversation anywhere, or the empty state.

## Project data and execution scope

Add nullable `workspace_id` to durable session metadata with a forward database migration. The service validates a non-null project ID against current authorized workspace grants at creation. Existing records migrate to null. The session response includes the project ID. Existing clients that create sessions without one continue to work and create unassigned sessions; the Electron UI always sends one for new project conversations. Add a bounded title-update endpoint and keep archive/restore endpoints. Session title and project association are never inferred from the path text shown in the UI.

For bound sessions, construct model tool context from the selected workspace's local tool specs and enforce the same workspace ID at tool execution. A forged or stale tool call cannot access another granted project. Docker tools tied to another workspace are excluded. Project-independent capabilities keep their existing policy and approval checks. An unassigned legacy session preserves current behavior. The service refuses a new submission for a bound project that is no longer granted. This changes local service behavior only as needed to make Electron project membership real.

## Execution activity

Keep the conversation as one chronological reading surface. User messages, assistant messages, completed tool batches, and the current live run appear in sequence. Each tool activity card shows a safe action name, a human-readable status, available bounded summary, and artifact count. It can expand for details; long output stays bounded and scrollable. The current step shows pending/running/approval states, and an approval card keeps the existing preview and decision buttons. The final result card shows completion or a recoverable failure and links to available artifacts or the inspector. The inspector remains available for detailed run metadata and cancellation.

Use the existing run event stream to refresh the current run projection during execution, not only after the stream settles. Debounce projection reads, ignore stale run IDs and non-increasing journal versions, and refresh the timeline when completed steps become durable. Do not duplicate a tool batch once it appears in history. If event streaming stops, show the current reconnect notice without pretending that steps are still live. Do not show raw provider errors, unbounded tool output, or invented file diffs when the API has only summaries and artifact metadata.

## Validation

- Service tests: migration preserves old sessions, project validation, title persistence, archived listing/restoration, project-scoped tool catalogue and execution rejection, removed-project behavior.
- Renderer tests: project grouping/picker, session rename/archive/restore, fallback selection, empty/legacy/unavailable states, live-to-historical activity handoff, approval and failure cards, narrow overlay keyboard behavior.
- Electron tests: hidden menu remains keyboard accessible; File/Edit/View actions and shortcuts remain usable.
- Run the project quality gates, rebuild the checked-in desktop assets, and verify the Windows installer workflow. Inspect the Electron layout at normal and narrow window widths where a native desktop is available.

## Builder decisions left open

The implementation may choose the internal API names, migration mechanics, icon assets, and exact spacing. It must preserve the behavior and states above. The next step after approval is a Superpowers implementation plan; no product code changes precede that approval.
