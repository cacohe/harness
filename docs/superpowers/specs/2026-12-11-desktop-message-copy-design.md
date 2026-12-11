# Desktop Message Copy Design

## Goal

Make copying ordinary conversation messages in the Electron desktop app feel like a compact coding agent action. Preserve the exact message text and existing trusted clipboard bridge.

## Approved interaction

- Assistant messages keep their role heading and place a small overlapping-sheets icon in an action row below the message. The action remains visible.
- User messages place the icon at the upper right inside the bubble. It appears on hover or keyboard focus, and stays visible on touch devices.
- The icon button has a native “Copy message” tooltip and a role-specific accessible name. After success, the icon becomes a checkmark for two seconds. Clipboard failure shows a brief, quiet popover without moving the message. Screen readers receive status announcements.
- Subsequent copy attempts supersede older results. Status timers are cleaned up when a message unmounts.

## Scope and alternatives

Only user and assistant text messages change. Tool batches and Electron IPC stay as they are. A text button would preserve the current visual noise; an action row above assistant text would keep the control competing with the role heading. Both were rejected in the already approved recommendation. Code block copying is outside this change because the renderer currently shows plain message text, not rendered code blocks.

## Verification

Use red-green component tests for exact clipboard content, placement and icon states, success timeout, failure feedback, repeated requests, and accessible names. Run the desktop UI tests, lint, typecheck, build, and generated asset comparison.
