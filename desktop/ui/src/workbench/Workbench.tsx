import { useEffect, useRef, useState } from "react";

import type { ApiClient } from "../api/client";
import type { WorkspaceView } from "../app/DesktopContext";
import type { SessionController } from "../sessions/useSessions";
import { useTimeline } from "../sessions/useTimeline";
import { useCurrentRun } from "../runs/useCurrentRun";
import { ConversationPane } from "./ConversationPane";
import { RunContextPane } from "./RunContextPane";
import { ProjectChangesPane } from "./ProjectChangesPane";
import { SessionPane } from "./SessionPane";
import "./workbench.css";

const CONTEXT_KEY = "harness.run-context-collapsed";
const SESSIONS_KEY = "harness.sessions-collapsed";
const runLabels: Record<string, string> = {
  created: "Queued", running: "Running", waiting_approval: "Approval required",
  completed: "Completed", failed: "Failed", cancelled: "Cancelled",
};

export type WorkbenchProps = {
  client: ApiClient;
  sessions: SessionController;
  selectedSessionId: string | null;
  workspaces?: WorkspaceView[];
  model?: string;
  onOpenModelSettings?: () => void;
  onAddProject?: () => void;
};

export function Workbench({ client, sessions, selectedSessionId, workspaces = [], model, onOpenModelSettings, onAddProject }: WorkbenchProps) {
  const activeId = selectedSessionId ?? "";
  const [drafts, setDrafts] = useState(() => new Map<string, { message: string; revision: number }>());
  function setMessage(message: string) {
    setDrafts((current) => {
      const previous = current.get(activeId);
      if (message === (previous?.message ?? "")) return current;
      const next = new Map(current);
      next.set(activeId, { message, revision: (previous?.revision ?? 0) + 1 });
      return next;
    });
  }
  function clearMessage(revision: number) {
    setDrafts((current) => {
      if (current.get(activeId)?.revision !== revision) return current;
      const next = new Map(current);
      next.delete(activeId);
      return next;
    });
  }

  if (!selectedSessionId) {
    return <div className="workbench workbench--empty workbench--context-collapsed">
      <SessionPane sessions={sessions} workspaces={workspaces} onAddProject={onAddProject} />
      <div className="workbench__primary"><div className="conversation__empty"><h2>Start a project conversation</h2><p>Select a project in the sidebar to create a session.</p></div></div>
    </div>;
  }
  return (
    <SelectedSessionWorkbench
      onOpenModelSettings={onOpenModelSettings}
      onAddProject={onAddProject}
      key={selectedSessionId}
      message={drafts.get(selectedSessionId)?.message ?? ""}
      draftRevision={drafts.get(selectedSessionId)?.revision ?? 0}
      setMessage={setMessage}
      clearMessage={clearMessage}
      client={client}
      sessions={sessions}
      selectedSessionId={selectedSessionId}
      workspaces={workspaces}
      model={model}
    />
  );
}

function SelectedSessionWorkbench({ client, sessions, selectedSessionId, workspaces, model, onOpenModelSettings, onAddProject, message, draftRevision, setMessage, clearMessage }: Omit<WorkbenchProps, "selectedSessionId"> & { selectedSessionId: string } & {
  message: string;
  draftRevision: number;
  setMessage: (message: string) => void;
  clearMessage: (revision: number) => void;
}) {
  const timeline = useTimeline(client, selectedSessionId);
  const currentRun = useCurrentRun(client, selectedSessionId, sessions.currentRun, timeline.refresh);
  const sessionsToggle = useRef<HTMLButtonElement>(null);
  const contextToggle = useRef<HTMLButtonElement>(null);
  const [sessionsCollapsed, setSessionsCollapsed] = useState(
    () => Boolean(window.matchMedia?.("(max-width: 720px)").matches)
      || (window.harnessDesktop?.getPanelCollapsed?.("sessions") ?? (localStorage.getItem(SESSIONS_KEY) === "true")),
  );
  const [contextCollapsed, setContextCollapsed] = useState(
    () => window.harnessDesktop?.getPanelCollapsed?.("context") ?? (localStorage.getItem(CONTEXT_KEY) !== "false"),
  );
  const [contextTab, setContextTab] = useState<"run" | "changes">("run");
  const [renaming, setRenaming] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const previousPanels = useRef({ sessionsCollapsed, contextCollapsed });

  function savePanel(panel: "sessions" | "context", collapsed: boolean) {
    if (window.harnessDesktop?.setPanelCollapsed) window.harnessDesktop.setPanelCollapsed(panel, collapsed);
    else localStorage.setItem(panel === "sessions" ? SESSIONS_KEY : CONTEXT_KEY, String(collapsed));
  }

  function toggleSessions() {
    const collapsed = !sessionsCollapsed;
    savePanel("sessions", collapsed);
    setSessionsCollapsed(collapsed);
  }

  function toggleContext() {
    const collapsed = !contextCollapsed;
    savePanel("context", collapsed);
    setContextCollapsed(collapsed);
  }

  function showChanges() {
    setContextTab("changes");
    savePanel("context", false);
    setContextCollapsed(false);
  }

  useEffect(() => {
    const previous = previousPanels.current;
    if (previous.sessionsCollapsed && !sessionsCollapsed && window.matchMedia?.("(max-width: 720px)").matches) {
      document.querySelector<HTMLButtonElement>("#sessions-panel button:not([disabled])")?.focus();
    }
    if (previous.contextCollapsed && !contextCollapsed && window.matchMedia?.("(max-width: 1120px)").matches) {
      document.getElementById("run-context-panel")?.focus();
    }
    previousPanels.current = { sessionsCollapsed, contextCollapsed };
  }, [sessionsCollapsed, contextCollapsed]);

  useEffect(() => {
    function handleOverlayKey(event: KeyboardEvent) {
      if (event.defaultPrevented || (event.target instanceof Element
        && event.target.closest("dialog, .appearance[open]"))) return;
      const contextOverlay = !contextCollapsed && window.matchMedia?.("(max-width: 1120px)").matches;
      const sessionsOverlay = !sessionsCollapsed && window.matchMedia?.("(max-width: 720px)").matches;
      if (event.key === "Tab") {
        const panel = document.getElementById(contextOverlay ? "run-context-panel" : sessionsOverlay ? "sessions-panel" : "");
        if (!panel) return;
        const focusable = [...panel.querySelectorAll<HTMLElement>("button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [href], [tabindex]:not([tabindex='-1'])")];
        const first = focusable[0];
        const last = focusable.at(-1);
        if (!first) { event.preventDefault(); panel.focus(); return; }
        if (!panel.contains(document.activeElement) || document.activeElement === panel
          || (event.shiftKey && document.activeElement === first)
          || (!event.shiftKey && document.activeElement === last)) {
          event.preventDefault();
          (event.shiftKey ? last : first)?.focus();
        }
        return;
      }
      if (event.key !== "Escape") return;
      if (contextOverlay) {
        savePanel("context", true);
        setContextCollapsed(true);
        contextToggle.current?.focus();
      } else if (sessionsOverlay) {
        savePanel("sessions", true);
        setSessionsCollapsed(true);
        sessionsToggle.current?.focus();
      }
    }
    document.addEventListener("keydown", handleOverlayKey);
    return () => document.removeEventListener("keydown", handleOverlayKey);
  }, [contextCollapsed, sessionsCollapsed]);

  const selected = sessions.selectedSession?.session_id === selectedSessionId ? sessions.selectedSession : sessions.sessions.find((session) => session.session_id === selectedSessionId);
  const status = currentRun.run?.status ?? "idle";

  return (
    <div className={`workbench ${sessionsCollapsed ? "workbench--sessions-collapsed" : ""} ${contextCollapsed ? "workbench--context-collapsed" : ""}`}>
      {!sessionsCollapsed ? <SessionPane sessions={sessions} workspaces={workspaces} activeRun={currentRun.run} onAddProject={onAddProject} /> : null}
      {!sessionsCollapsed && <button type="button" tabIndex={-1} aria-label="Close sessions panel" className="workbench__scrim workbench__scrim--sessions" onClick={toggleSessions} />}
      <div className="workbench__primary">
        <header className="workbench__toolbar">
          <div className="workbench__toolbar-start">
            <button ref={sessionsToggle} type="button" className="panel-toggle" onClick={toggleSessions} aria-label={sessionsCollapsed ? "Show sessions" : "Hide sessions"} aria-controls="sessions-panel" aria-expanded={!sessionsCollapsed} title={sessionsCollapsed ? "Show sessions" : "Hide sessions"}>
              <span className="panel-icon panel-icon--sessions" aria-hidden="true" />
            </button>
            <span className="workbench__toolbar-divider" aria-hidden="true" />
            <div className="workbench__title"><small>{selected?.workspace_id ? workspaces?.find((item) => item.workspace_id === selected.workspace_id)?.root.split(/[\\/]/).filter(Boolean).at(-1) || "Unavailable project" : "Unassigned"}</small>{renaming && !selected?.archived ? <form onSubmit={(event) => { event.preventDefault(); setRenaming(false); if (newTitle.trim()) void sessions.renameSession(selectedSessionId, newTitle.trim()); }}><input autoFocus aria-label="Conversation title" value={newTitle} maxLength={256} onChange={(event) => setNewTitle(event.target.value)} onKeyDown={(event) => { if (event.key === "Escape") setRenaming(false); }} /></form> : <h2 title={selected?.title ?? "New conversation"}>{selected?.title || "New conversation"}</h2>}</div>
            {selected && !selected.archived && !renaming ? <button type="button" className="panel-toggle" aria-label="Rename conversation" onClick={() => { setNewTitle(selected.title || ""); setRenaming(true); }}>✎</button> : null}
          </div>
          <div className="workbench__toolbar-end">
            <button type="button" className="workbench__changes-button" aria-pressed={!contextCollapsed && contextTab === "run"} onClick={() => { setContextTab("run"); savePanel("context", false); setContextCollapsed(false); }}>Activity</button>
            {selected?.workspace_id && !selected.archived && <button type="button" className="workbench__changes-button" onClick={showChanges}>Changes</button>}
            <span className={`workbench__status workbench__status--${status}`}><span aria-hidden="true" />{runLabels[status] ?? "Ready"}</span>
            <button ref={contextToggle} type="button" className="panel-toggle" onClick={toggleContext} aria-label={contextCollapsed ? "Show run context" : "Collapse run context"} aria-controls="run-context-panel" aria-expanded={!contextCollapsed} title={contextCollapsed ? "Show run context" : "Collapse run context"}>
              <span className="panel-icon panel-icon--context" aria-hidden="true" />
            </button>
          </div>
        </header>
        <ConversationPane timeline={timeline} currentRun={currentRun} message={message} draftRevision={draftRevision} setMessage={setMessage} clearMessage={clearMessage}
          client={client}
          model={model}
          project={selected?.workspace_id ? workspaces?.find((item) => item.workspace_id === selected.workspace_id)?.root.split(/[\\/]/).filter(Boolean).at(-1) || "Unavailable project" : "Unassigned"}
          readOnlyReason={selected?.archived ? "This conversation is archived. Restore it to continue." : selected?.workspace_id && !workspaces?.some((item) => item.workspace_id === selected.workspace_id) ? "This project is unavailable. Add the folder in Projects to continue." : undefined}
          onOpenModelSettings={onOpenModelSettings}
          onAccepted={() => {
            if (!selected?.title) {
              void sessions.refreshSessionTitle(selectedSessionId);
            }
          }}
        />
      </div>
      {!contextCollapsed && <button type="button" tabIndex={-1} aria-label="Close run context panel" className="workbench__scrim workbench__scrim--context" onClick={toggleContext} />}
      {!contextCollapsed ? contextTab === "changes" && selected?.workspace_id && !selected.archived
        ? <ProjectChangesPane client={client} sessionId={selectedSessionId} refreshKey={currentRun.run?.terminal ? currentRun.run.journal_version : 0} />
        : <RunContextPane run={currentRun.run} currentRun={currentRun} /> : null}
    </div>
  );
}
