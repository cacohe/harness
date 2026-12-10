# Archived conversation read-only access

## Intent

Archived conversations remain inspectable without becoming mutable. Switching the sidebar to
**Archived** shows the archived list with no conversation selected. Selecting an archived row
loads its run and timeline in the existing workbench, disables the composer, and allows restoring
the conversation. A per-conversation read failure must not replace the entire workbench.

## Access model

- Active-only ownership remains the default for every state-changing operation.
- Session-scoped read endpoints may resolve archived records explicitly.
- Archived current-run reads load the terminal journal head without opening a runtime handle.
- Timeline reads accept an archived record after profile ownership is verified.
- Existing run mutation, approval, cancellation, and submission boundaries remain active-only.

## UI behavior

- Changing between Active and Archived clears the selected session and current run.
- The destination list loads without automatically selecting its first item.
- Clicking an archived row selects it and loads read-only history.
- A failed selected-run request is reported locally while the sidebar and view toggles remain usable.

## Approaches considered

- **Frontend-only deselection:** avoids the immediate crash but archived rows still fail when clicked.
- **Globally expose archived records:** small code change but risks enabling archived mutations.
- **Explicit read/write ownership split (chosen):** permits the intended read-only flow while retaining
  the existing mutation boundary.

## Verification

Service tests cover archived run/timeline reads and continued mutation denial. Renderer tests cover
view-change deselection, explicit archived selection, and nonfatal selected-run failures. The final
desktop check covers Active to Archived, no automatic selection, explicit read-only selection, and
returning to Active.
