import { useEffect, useRef, useState } from "react";

import type { WorkspaceView } from "../app/DesktopContext";
import type { RunView, SessionView } from "../api/types";
import type { SessionController } from "../sessions/useSessions";

const time = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

function projectName(root: string) {
  return root.split(/[\\/]/).filter(Boolean).at(-1) || root;
}

export function SessionPane({ sessions, workspaces = [], activeRun, onAddProject }: { sessions: SessionController; workspaces?: WorkspaceView[]; activeRun?: RunView | null; onAddProject?: () => void }) {
  const [newProject, setNewProject] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const searchRef = useRef<HTMLInputElement>(null);
  const [collapsedGroups, setCollapsedGroups] = useState<string[]>(() => {
    try {
      const value = JSON.parse(localStorage.getItem("harness.collapsed-projects") || "[]");
      return Array.isArray(value) ? value.filter((item) => typeof item === "string") : [];
    } catch { return []; }
  });
  function toggleGroup(id: string) {
    setCollapsedGroups((current) => {
      const next = current.includes(id) ? current.filter((item) => item !== id) : [...current, id];
      localStorage.setItem("harness.collapsed-projects", JSON.stringify(next));
      return next;
    });
  }
  const availableIds = new Set(workspaces.map((item) => item.workspace_id));
  const project = availableIds.has(newProject) ? newProject : workspaces[0]?.workspace_id;
  const groups = [
    ...workspaces.map((workspace) => ({
      id: workspace.workspace_id,
      label: projectName(workspace.root),
      title: workspace.root,
      items: sessions.sessions.filter((item) => item.workspace_id === workspace.workspace_id),
    })),
    { id: "unassigned", label: "Unassigned", title: "Older conversations without a project", items: sessions.sessions.filter((item) => item.workspace_id === null) },
    { id: "unavailable", label: "Unavailable projects", title: "Project access was removed", items: sessions.sessions.filter((item) => item.workspace_id !== null && !availableIds.has(item.workspace_id)) },
  ].filter((group) => group.items.length > 0 || (workspaces.length === 1 && group.id === workspaces[0]?.workspace_id));

  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      if (event.defaultPrevented || event.target instanceof HTMLElement && event.target.closest("dialog")) return;
      const mod = event.ctrlKey || event.metaKey;
      if (mod && event.key.toLowerCase() === "k") {
        event.preventDefault(); searchRef.current?.focus(); return;
      }
      if (mod && event.key.toLowerCase() === "n" && project && sessions.view === "active") {
        event.preventDefault(); void sessions.createSession(project); return;
      }
      if (event.altKey && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
        const ids = sessions.sessions.map((item) => item.session_id);
        if (!ids.length) return;
        event.preventDefault();
        const position = ids.indexOf(sessions.selectedSessionId ?? "");
        const next = event.key === "ArrowDown" ? Math.min(ids.length - 1, position + 1) : Math.max(0, position - 1);
        sessions.selectSession(ids[next]);
      }
    }
    document.addEventListener("keydown", shortcut);
    return () => document.removeEventListener("keydown", shortcut);
  }, [project, sessions]);

  async function saveRename(session: SessionView) {
    const title = editTitle.trim();
    setEditing(null);
    if (title && title !== session.title) await sessions.renameSession(session.session_id, title);
  }

  return <nav id="sessions-panel" className="workbench__sessions" aria-label="Sessions">
    <div className="pane-heading"><h2>Projects</h2><span className="sidebar-shortcut">⌘K</span></div>
    <div className="sidebar-create">
      <label htmlFor="new-session-project">New session in</label>
      <select id="new-session-project" value={project || ""} onChange={(event) => setNewProject(event.target.value)} disabled={!workspaces.length}>
        {!workspaces.length ? <option value="">No project selected</option> : null}
        {workspaces.map((workspace) => <option key={workspace.workspace_id} value={workspace.workspace_id}>{projectName(workspace.root)}</option>)}
      </select>
      <button type="button" className="quiet-button" disabled={!project || sessions.creating || sessions.view === "archived"} onClick={() => { if (project) void sessions.createSession(project); }}>
        {sessions.creating ? "Creating…" : "+ New session"}
      </button>
      <button type="button" className="sidebar-add-project" onClick={onAddProject}>Add project…</button>
    </div>
    <label className="sidebar-search-label" htmlFor="session-search">Search conversations</label>
    <input ref={searchRef} id="session-search" className="sidebar-search" type="search" value={sessions.query} onChange={(event) => sessions.setQuery(event.target.value)} placeholder="Search conversations" />
    <div className="sidebar-controls">
      <div role="group" aria-label="Session view">
        <button type="button" aria-pressed={sessions.view === "active"} onClick={() => sessions.setView("active")}>Active</button>
        <button type="button" aria-pressed={sessions.view === "archived"} onClick={() => sessions.setView("archived")}>Archived</button>
      </div>
      <label>Sort <select aria-label="Sort sessions" value={sessions.sort} onChange={(event) => sessions.setSort(event.target.value as "recent" | "title")}>
        <option value="recent">Recent</option><option value="title">Name</option>
      </select></label>
    </div>
    {sessions.mutationError ? <p role="alert" className="sidebar-error">{sessions.mutationError}</p> : null}
    {!workspaces.length ? <p className="sidebar-empty">Add a project using Projects in the top bar to start a new session.</p> : null}
    {!sessions.sessions.length ? <p className="sidebar-empty">{sessions.query ? "No matching conversations." : sessions.view === "archived" ? "No archived conversations." : "No conversations yet."}</p> : null}
    {groups.map((group) => <section className="sidebar-group" key={group.id} aria-label={group.label}>
      <h3 title={group.title}><button type="button" aria-expanded={!collapsedGroups.includes(group.id)} onClick={() => toggleGroup(group.id)}>{collapsedGroups.includes(group.id) ? "▸" : "▾"} {group.label}</button><span>{group.items.length}</span></h3>
      {!collapsedGroups.includes(group.id) && <ul>{group.items.map((session) => {
        const status = session.session_id === activeRun?.session_id ? activeRun.status : sessions.tasks.find((task) => task.session_id === session.session_id)?.status;
        return <li key={session.session_id} className="sidebar-session">
          {editing === session.session_id ? <form className="sidebar-rename" onSubmit={(event) => { event.preventDefault(); void saveRename(session); }}>
            <input autoFocus aria-label="Session name" value={editTitle} maxLength={256} onChange={(event) => setEditTitle(event.target.value)} onKeyDown={(event) => { if (event.key === "Escape") setEditing(null); }} onBlur={() => void saveRename(session)} />
          </form> : <button type="button" className="sidebar-session__main" aria-current={session.session_id === sessions.selectedSessionId ? "page" : undefined} onClick={() => sessions.selectSession(session.session_id)}>
            <span className="sidebar-session__title">{session.pinned ? <span aria-label="Pinned">◆ </span> : null}{session.title || "New conversation"}</span>
            <small><time dateTime={session.updated_at} title={time.format(new Date(session.updated_at))}>{time.format(new Date(session.updated_at))}</time>{status ? <span className={`sidebar-session__status sidebar-session__status--${status}`}> · {status === "waiting_approval" ? "Approval" : status === "completed" ? "Completed" : status}</span> : null}</small>
          </button>}
          <details className="sidebar-session__menu"><summary aria-label={`Actions for ${session.title || "New conversation"}`}>⋯</summary><div className="sidebar-session__actions">
            {session.workspace_id && availableIds.has(session.workspace_id) && sessions.view === "active" ? <button type="button" onClick={() => void sessions.createSession(session.workspace_id || undefined)}>New in this project</button> : null}
            {sessions.view === "active" && !session.archived ? <>
              <button type="button" onClick={() => { setEditTitle(session.title || ""); setEditing(session.session_id); }}>Rename</button>
              <button type="button" onClick={() => void sessions.pinSession(session.session_id, !session.pinned)}>{session.pinned ? "Unpin" : "Pin"}</button>
            </> : null}
            {session.workspace_id === null && sessions.view === "active" ? workspaces.map((workspace) => <button key={workspace.workspace_id} type="button" onClick={() => void sessions.assignProject(session.session_id, workspace.workspace_id)}>Move to {projectName(workspace.root)}</button>) : null}
            {session.archived ? <button type="button" onClick={() => void sessions.restoreSession(session.session_id)}>Restore</button> : <button type="button" onClick={() => void sessions.archiveSession(session.session_id)}>Archive</button>}
          </div></details>
        </li>;
      })}</ul>}
    </section>)}
    {sessions.hasMore ? <button type="button" className="sidebar-more" onClick={() => void sessions.loadMore()}>Load more conversations</button> : null}
  </nav>;
}
