import type { SessionController } from "../sessions/useSessions";

export function SessionPane({ sessions }: { sessions: SessionController }) {
  return (
    <nav className="workbench__sessions" aria-label="Sessions">
      <div className="pane-heading">
        <h2>Sessions</h2>
        <button
          type="button"
          className="quiet-button"
          onClick={() => void sessions.createSession()}
          disabled={sessions.creating}
        >
          {sessions.creating ? "Creating…" : "+ New"}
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
              <span>{session.title || "Untitled session"}</span>
              <small>{session.session_id.slice(0, 8)}</small>
            </button>
          </li>
        ))}
      </ul>
    </nav>
  );
}
