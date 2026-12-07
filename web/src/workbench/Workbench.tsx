import { useState, type SetStateAction } from "react";

import type { ApiClient } from "../api/client";
import type { SessionController } from "../sessions/useSessions";
import { useTimeline } from "../sessions/useTimeline";
import { useCurrentRun } from "../runs/useCurrentRun";
import { ConversationPane } from "./ConversationPane";
import { RunContextPane } from "./RunContextPane";
import { SessionPane } from "./SessionPane";
import "./workbench.css";

const CONTEXT_KEY = "harness.run-context-collapsed";
const SESSIONS_KEY = "harness.sessions-collapsed";

export type WorkbenchProps = {
  client: ApiClient;
  sessions: SessionController;
  selectedSessionId: string;
};

export function Workbench({ client, sessions, selectedSessionId }: WorkbenchProps) {
  const [drafts, setDrafts] = useState(() => new Map<string, string>());
  function setMessage(change: SetStateAction<string>) {
    setDrafts((current) => {
      const previous = current.get(selectedSessionId) ?? "";
      const value = typeof change === "function" ? change(previous) : change;
      if (value === previous) return current;
      const next = new Map(current);
      if (value) next.set(selectedSessionId, value);
      else next.delete(selectedSessionId);
      return next;
    });
  }

  return (
    <SelectedSessionWorkbench
      key={selectedSessionId}
      message={drafts.get(selectedSessionId) ?? ""}
      setMessage={setMessage}
      client={client}
      sessions={sessions}
      selectedSessionId={selectedSessionId}
    />
  );
}

function SelectedSessionWorkbench({ client, sessions, selectedSessionId, message, setMessage }: WorkbenchProps & {
  message: string;
  setMessage: (change: SetStateAction<string>) => void;
}) {
  const timeline = useTimeline(client, selectedSessionId);
  const currentRun = useCurrentRun(client, selectedSessionId, sessions.currentRun, timeline.refresh);
  const [sessionsCollapsed, setSessionsCollapsed] = useState(
    () => window.harnessDesktop?.getPanelCollapsed("sessions") ?? (localStorage.getItem(SESSIONS_KEY) === "true"),
  );
  const [contextCollapsed, setContextCollapsed] = useState(
    () => window.harnessDesktop?.getPanelCollapsed("context") ?? (localStorage.getItem(CONTEXT_KEY) === "true"),
  );

  function toggleSessions() {
    const collapsed = !sessionsCollapsed;
    if (window.harnessDesktop) window.harnessDesktop.setPanelCollapsed("sessions", collapsed);
    else localStorage.setItem(SESSIONS_KEY, String(collapsed));
    setSessionsCollapsed(collapsed);
  }

  function toggleContext() {
    const collapsed = !contextCollapsed;
    if (window.harnessDesktop) window.harnessDesktop.setPanelCollapsed("context", collapsed);
    else localStorage.setItem(CONTEXT_KEY, String(collapsed));
    setContextCollapsed(collapsed);
  }

  return (
    <div className={`workbench ${sessionsCollapsed ? "workbench--sessions-collapsed" : ""} ${contextCollapsed ? "workbench--context-collapsed" : ""}`}>
      <button type="button" className="pane-toggle pane-toggle--sessions" onClick={toggleSessions} aria-expanded={!sessionsCollapsed}>
        {sessionsCollapsed ? "Show sessions" : "Hide sessions"}
      </button>
      {!sessionsCollapsed ? <SessionPane sessions={sessions} /> : null}
      <ConversationPane timeline={timeline} currentRun={currentRun} message={message} setMessage={setMessage}
        onAccepted={() => {
          if (!sessions.sessions.find((session) => session.session_id === selectedSessionId)?.title) {
            void sessions.refreshSessionTitle(selectedSessionId);
          }
        }}
      />
      {!contextCollapsed ? <RunContextPane run={currentRun.run} currentRun={currentRun} /> : null}
      <button type="button" className="pane-toggle pane-toggle--context" onClick={toggleContext} aria-expanded={!contextCollapsed}>
        {contextCollapsed ? "Show run context" : "Collapse run context"}
      </button>
    </div>
  );
}
