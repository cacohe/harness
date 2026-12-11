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
  useEffect(() => {
    if (open && !dialog.current?.open) dialog.current?.showModal();
    if (!open && dialog.current?.open) dialog.current.close();
  }, [open]);

  async function add() {
    setBusy(true); setError("");
    try {
      const result = await window.harnessDesktop?.chooseProject(token);
      if (result && "project" in result) onChanged();
    } catch (cause) {
      setError(projectError(cause, "Project could not be added."));
    } finally { setBusy(false); }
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

  return <dialog ref={dialog} className="projects-panel" aria-label="Projects" onClose={onClose}>
    <header><div><h2>Projects</h2><p>Choose folders for your conversations and local tools.</p></div><button type="button" aria-label="Close projects" onClick={onClose}>✕</button></header>
    {error ? <p role="alert" className="projects-panel__error">{error}</p> : null}
    <ul>{workspaces.map((workspace) => <li key={workspace.workspace_id}>
      <div><strong>{projectName(workspace.root)}</strong><small title={workspace.root}>{workspace.root}</small></div>
      <button type="button" disabled={busy} onClick={() => { onNewSession(workspace.workspace_id); onClose(); }}>New conversation</button>
      <button type="button" disabled={busy} onClick={() => void remove(workspace.workspace_id)}>Remove</button>
    </li>)}</ul>
    {!workspaces.length ? <p>No project folders yet.</p> : null}
    <footer><button type="button" disabled={busy} title="Closes the workbench to change advanced settings" onClick={() => window.harnessDesktop?.openSettings()}>Advanced settings</button><button type="button" disabled={busy} onClick={() => void add()}>{busy ? "Working…" : "Add project…"}</button></footer>
  </dialog>;
}
