import { useEffect, useState } from "react";

import type { ApiClient } from "../api/client";

type ChangedFile = { path: string; status: string; staged: boolean; untracked: boolean };
type Changes = { files: ChangedFile[]; truncated: boolean };
type Diff = { path: string; diff: string; truncated: boolean };

function changesResponse(value: unknown): Changes {
  if (!value || typeof value !== "object" || !("files" in value) || !Array.isArray(value.files)
    || !("truncated" in value) || typeof value.truncated !== "boolean") throw new Error("Invalid changes response");
  const files = value.files.map((item: unknown) => {
    if (!item || typeof item !== "object" || !("path" in item) || typeof item.path !== "string"
      || !("status" in item) || typeof item.status !== "string"
      || !("staged" in item) || typeof item.staged !== "boolean"
      || !("untracked" in item) || typeof item.untracked !== "boolean") throw new Error("Invalid changed file");
    return { path: item.path, status: item.status, staged: item.staged, untracked: item.untracked };
  });
  if (files.length > 256) throw new Error("Too many changed files");
  return { files, truncated: value.truncated };
}

function diffResponse(value: unknown): Diff {
  if (!value || typeof value !== "object" || !("path" in value) || typeof value.path !== "string"
    || !("diff" in value) || typeof value.diff !== "string" || value.diff.length > 262_144
    || !("truncated" in value) || typeof value.truncated !== "boolean") throw new Error("Invalid diff response");
  return { path: value.path, diff: value.diff, truncated: value.truncated };
}

export function ProjectChangesPane({ client, sessionId, refreshKey = 0 }: { client: ApiClient; sessionId: string; refreshKey?: number }) {
  const [changes, setChanges] = useState<Changes | null>(null);
  const [selected, setSelected] = useState("");
  const [diff, setDiff] = useState<Diff | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    void client.requestDecoded("GET", `/v1/sessions/${encodeURIComponent(sessionId)}/project-changes`, changesResponse, { signal: abort.signal }).then((result) => {
      if (abort.signal.aborted) return;
      setChanges(result);
      setSelected((value) => result.files.some((item) => item.path === value) ? value : "");
      setLoading(false);
      setError("");
    }).catch(() => { if (!abort.signal.aborted) { setLoading(false); setError("Project changes could not be loaded. Check that this folder is a Git project."); } });
    return () => abort.abort();
  }, [client, sessionId, refreshKey, revision]);
  useEffect(() => {
    if (!selected) return;
    const abort = new AbortController();
    void client.requestDecoded("GET", `/v1/sessions/${encodeURIComponent(sessionId)}/project-changes/diff?${new URLSearchParams({ path: selected })}`, diffResponse, { signal: abort.signal }).then((result) => {
      if (!abort.signal.aborted) { setDiff(result); setError(""); }
    }).catch(() => { if (!abort.signal.aborted) setError("This diff could not be loaded."); });
    return () => abort.abort();
  }, [client, selected, sessionId, refreshKey, revision]);
  return <aside id="run-context-panel" className="workbench__context project-changes" aria-label="Project changes" tabIndex={-1}>
    <div className="pane-heading"><div><small className="workbench__inspector-kicker">SHARED CHECKOUT</small><h2>Project changes</h2></div><button type="button" className="panel-toggle" aria-label="Refresh changes" onClick={() => { setLoading(true); setDiff(null); setRevision((value) => value + 1); }}>↻</button></div>
    <p className="project-changes__note">Changes in this project folder, including edits outside this conversation.</p>
    {loading ? <p role="status">Loading changes…</p> : null}
    {error ? <p role="alert">{error}</p> : null}
    {changes?.truncated ? <p role="status">Showing the first 256 changed paths.</p> : null}
    {changes && !changes.files.length ? <p>No changes in this project.</p> : null}
    {changes && <ul className="project-changes__files">{changes.files.map((file) => <li key={file.path}><button type="button" aria-current={selected === file.path ? "true" : undefined} onClick={() => { setSelected(file.path); setDiff(null); }}><span>{file.path}</span><small>{file.untracked ? "Untracked" : file.staged ? "Staged" : "Modified"}</small></button></li>)}</ul>}
    {selected && diff ? <section className="project-changes__diff" aria-label={`Diff for ${selected}`}><h3>{selected}</h3>{diff.truncated ? <p>Diff preview was truncated.</p> : null}<pre>{diff.diff || "No text diff available for this file."}</pre></section> : null}
  </aside>;
}
