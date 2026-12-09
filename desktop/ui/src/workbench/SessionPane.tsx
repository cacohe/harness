import type { SessionController } from "../sessions/useSessions";

const createdTime = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});

export function SessionPane({ sessions }: { sessions: SessionController }) {
  return (
    <nav id="sessions-panel" className="workbench__sessions" aria-label="Sessions">
      <div className="pane-heading">
        <h2>Sessions</h2>
        <button
          type="button"
          className="quiet-button"
          onClick={() => void sessions.createSession()}
          disabled={sessions.creating}
        >
          {sessions.creating ? "Creating…" : "+ New session"}
        </button>
      </div>
      {sessions.mutationError ? <p role="alert">{sessions.mutationError}</p> : null}
      <ul>
        {sessions.sessions.map((session) => (
          <li key={session.session_id}>
            <button
              type="button"
              aria-current={session.session_id === sessions.selectedSessionId ? "page" : undefined}
              onClick={() => sessions.selectSession(session.session_id)}
            >
              <span>{session.title || "New conversation"}</span>
              <small><time dateTime={session.created_at} title="Created">{createdTime.format(new Date(session.created_at))}</time></small>
            </button>
          </li>
        ))}
      </ul>
    </nav>
  );
}
