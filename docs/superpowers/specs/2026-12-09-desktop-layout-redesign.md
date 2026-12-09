# Desktop Layout Redesign

## Intent

Rework the Electron desktop renderer around a Codex-style task workspace: a persistent session rail, a spacious conversation, and run details on demand. The desktop renderer is the only product surface in scope. The design uses Harness branding and its existing capabilities rather than copying Codex assets or inventing a project switcher.

## Layout

- Keep the native Electron window, its 1260 × 840 default size, and its 360 × 560 minimum size.
- Use a compact application bar for Harness, current project and model, appearance, model settings, and project settings. Long context values truncate with their full value available on hover.
- Give the session rail an approximately 248 px width. Put New session first, followed by a recent session list with a visible selected state and secondary creation time. Preserve session selection and per-session drafts.
- Give the conversation a compact header with the selected title, a textual run state, and controls to show or hide the rail and run details. Keep the reading column near 760 px and the composer near 780 px, centered in available space.
- Show user messages on the right, assistant text on the left, and tool activity as a compact grouped surface. Approval and failure recovery remain visible in the conversation even when details are hidden.
- On a fresh installation, hide run details by default. Respect a saved explicit choice on existing installations. When opened, the details panel is about 280 px wide and contains the existing status, tool list, and cancel action.
- At medium widths the details panel overlays the conversation. At narrow widths the session rail also overlays it. Escape closes an overlay and returns focus to its toggle.

## Visual and interaction rules

- Preserve system, light, and dark modes and the four existing accent choices. Use neutral surfaces, restrained separators, clear typography, and visible focus states.
- Keep Enter to send and Shift+Enter for a new line, submission disablement during a run, draft retention on failed sends, and approval controls.
- Represent loading, running, failed, cancelled, and approval states with text as well as color. Preserve reduced-motion support and keyboard access.
- Keep the existing settings and reconnect lifecycle, service APIs, and Electron security configuration.

## Alternatives

- A permanent three-column layout keeps current behavior but leaves a sparse details column occupying width when idle.
- The selected on-demand details layout gives the task conversation priority and retains inspectability without adding unsupported product features.

## Verification

Exercise layout controls and focus behavior in renderer tests, preference defaults and persistence in Electron tests, and the full renderer test, lint, typecheck, and build gates. Rebuild the checked-in `src/desktop/ui_dist` assets because the Windows release build verifies them against the renderer source.
