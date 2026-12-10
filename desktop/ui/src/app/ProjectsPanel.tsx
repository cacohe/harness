import { useEffect, useRef, useState } from "react";

import type { WorkspaceView } from "./DesktopContext";

function projectName(root: string) {
  return root.split(/[\\/]/).filter(Boolean).at(-1) || root;
}

function projectError(cause: unknown, fallback: string) {
  if (!(cause instanceof Error)) return fallback;
  return cause.message
    .replace(/^Error invoking remote method '[^']+':\s*(?:Error:\s*)?/, "")
    .replace(/^Error:\s*/, "") || fallback;
}

type ProjectSelection = { id: string; root: string; expiresAt: number };

export function ProjectsPanel({ open, onClose, token, workspaces, onChanged, onNewSession }: {
  open: boolean;
  onClose: () => void;
  token: string;
  workspaces: WorkspaceView[];
  onChanged: () => void;
  onNewSession: (workspaceId: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [selection, setSelection] = useState<ProjectSelection>();
  useEffect(() => {
    if (open && !dialog.current?.open) dialog.current?.showModal();
    if (!open && dialog.current?.open) dialog.current.close();
  }, [open]);

  async function add() {
    setBusy(true); setError("");
    try {
      const result = await window.harnessDesktop?.chooseProject();
      if (result && "selection" in result) setSelection(result.selection);
    } catch (cause) {
      setError(projectError(cause, "Project could not be added."));
    } finally { setBusy(false); }
  }

  async function authorize() {
    if (!selection) return;
    setBusy(true); setError("");
    try {
      const result = await window.harnessDesktop?.authorizeProject(token, selection.id);
      setSelection(undefined);
      if (result && "project" in result) onChanged();
    } catch (cause) {
      setSelection(undefined);
      setError(projectError(cause, "Project could not be added."));
    } finally { setBusy(false); }
  }

  async function cancelSelection() {
    const current = selection;
    setSelection(undefined);
    if (current) {
      try { await window.harnessDesktop?.cancelProjectSelection(current.id); }
      catch { /* The local selection expires automatically. */ }
    }
  }

  async function closePanel() {
    await cancelSelection();
    onClose();
  }

  async function remove(workspaceId: string) {
    setBusy(true); setError("");
    try {
      const result = await window.harnessDesktop?.removeProject(token, workspaceId);
      if (result && "removed" in result) onChanged();
    } catch (cause) {
      setError(projectError(cause, "Project could not be removed."));
    } finally { setBusy(false); }
  }

  return <dialog
    ref={dialog}
    className="projects-panel"
    aria-label="Projects"
    onCancel={(event) => { event.preventDefault(); void closePanel(); }}
  >
    <header><div><h2>{selection ? "Authorize project folder?" : "Projects"}</h2><p>{selection ? "Harness can read files in this folder and request changes. You will still approve tool actions separately." : "Choose folders for your conversations and local tools."}</p></div><button type="button" aria-label="Close projects" onClick={() => void closePanel()}>✕</button></header>
    {error ? <p role="alert" className="projects-panel__error">{error}</p> : null}
    {selection ? <section className="projects-panel__confirmation" aria-label="Selected project folder">
      <span>Selected folder</span>
      <code title={selection.root}>{selection.root}</code>
      <footer>
        <button type="button" disabled={busy} onClick={() => void cancelSelection()}>Cancel</button>
        <button type="button" disabled={busy} onClick={() => void authorize()}>{busy ? "Authorizing…" : "Authorize project"}</button>
      </footer>
    </section> : <>
    <ul>{workspaces.map((workspace) => <li key={workspace.workspace_id}>
      <div><strong>{projectName(workspace.root)}</strong><small title={workspace.root}>{workspace.root}</small></div>
      <button type="button" disabled={busy} onClick={() => { onNewSession(workspace.workspace_id); onClose(); }}>New conversation</button>
      <button type="button" disabled={busy} onClick={() => void remove(workspace.workspace_id)}>Remove</button>
    </li>)}</ul>
    {!workspaces.length ? <p>No project folders yet.</p> : null}
    <footer><button type="button" disabled={busy} title="Closes the workbench to change advanced settings" onClick={() => window.harnessDesktop?.openSettings()}>Advanced settings</button><button type="button" disabled={busy} onClick={() => void add()}>{busy ? "Working…" : "Add project…"}</button></footer>
    </>}
  </dialog>;
}
