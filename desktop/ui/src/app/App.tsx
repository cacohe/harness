import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { ApiClient, ApiError } from "../api/client";
import type { DesktopSession } from "../api/schema";
import {
  clearDesktopSession,
  exchangeBootstrap,
  loadDesktopSession,
} from "../auth/desktopSession";
import { useSessions } from "../sessions/useSessions";
import { Workbench } from "../workbench/Workbench";
import { DesktopContext, type WorkspaceView } from "./DesktopContext";
import { Appearance } from "./Appearance";
import { ModelSettings } from "./ModelSettings";
import { ProjectsPanel } from "./ProjectsPanel";
import "./app.css";

type AppState =
  | { kind: "exchanging"; fragment: string }
  | { kind: "validating"; session: DesktopSession }
  | { kind: "authenticated"; session: DesktopSession }
  | { kind: "missing" }
  | { kind: "unavailable" };

function initialState(): AppState {
  if (location.hash) return { kind: "exchanging", fragment: location.hash };
  const session = loadDesktopSession();
  return session ? { kind: "validating", session } : { kind: "missing" };
}

export function App({ fetcher = fetch }: { fetcher?: typeof fetch }) {
  if (!window.harnessDesktop) {
    return <Status title="Harness desktop required" detail="Run harness desktop to open the workbench." />;
  }
  return <DesktopApp fetcher={fetcher} />;
}

function DesktopApp({ fetcher }: { fetcher: typeof fetch }) {
  const [state, setState] = useState<AppState>(initialState);
  const exchangeRef = useRef<Promise<DesktopSession> | null>(null);
  const validationRef = useRef<{ token: string; promise: Promise<unknown> } | null>(null);

  useEffect(() => {
    if (state.kind !== "exchanging") return;
    let active = true;
    exchangeRef.current ??= exchangeBootstrap(state.fragment, fetcher);
    exchangeRef.current.then(
      (session) => active && setState({ kind: "validating", session }),
      () => active && setState({ kind: "unavailable" }),
    );
    return () => { active = false; };
  }, [fetcher, state]);

  useEffect(() => {
    if (state.kind !== "validating") return;
    let active = true;
    if (validationRef.current?.token !== state.session.token) {
      validationRef.current = {
        token: state.session.token,
        promise: new ApiClient(state.session, fetcher).request("GET", "/v1/sessions?limit=1"),
      };
    }
    validationRef.current.promise.then(
      () => active && setState({ kind: "authenticated", session: state.session }),
      (error) => {
        if (!active) return;
        if (error instanceof ApiError && error.status === 401) {
          clearDesktopSession();
          setState({ kind: "missing" });
        } else {
          setState({ kind: "unavailable" });
        }
      },
    );
    return () => { active = false; };
  }, [fetcher, state]);

  useEffect(() => {
    if (state.kind !== "authenticated") return;
    const remaining = Date.parse(state.session.expiresAt) - Date.now();
    const timer = window.setTimeout(() => {
      clearDesktopSession();
      setState({ kind: "missing" });
    }, Math.max(0, Math.min(remaining, 2_147_483_647)));
    return () => window.clearTimeout(timer);
  }, [state]);

  const onUnauthorized = useCallback(() => setState({ kind: "missing" }), []);

  if (state.kind === "exchanging" || state.kind === "validating") {
    return <Status title="Opening Harness" detail="Connecting to the local service…" />;
  }
  if (state.kind === "missing" || state.kind === "unavailable") {
    return <Status title="Reconnect to Harness" detail="Reconnect to authorize this window with the local service." reconnect={() => window.harnessDesktop?.reconnect()} />;
  }
  return <AuthenticatedShell session={state.session} fetcher={fetcher} onUnauthorized={onUnauthorized} />;
}

function AuthenticatedShell({ session, fetcher, onUnauthorized }: {
  session: DesktopSession;
  fetcher: typeof fetch;
  onUnauthorized: () => void;
}) {
  const client = useMemo(() => new ApiClient(session, fetcher, onUnauthorized), [fetcher, session, onUnauthorized]);
  const controller = useSessions(client);
  const [contextVersion, setContextVersion] = useState(0);
  const [modelSettingsOpenRequest, setModelSettingsOpenRequest] = useState(0);
  const [projectsOpen, setProjectsOpen] = useState(false);
  const [workspaces, setWorkspaces] = useState<WorkspaceView[]>([]);
  const [model, setModel] = useState("");
  const refreshContext = useCallback(() => setContextVersion((version) => version + 1), []);
  const selected = controller.selectedSession;
  const selectSession = controller.selectSession;
  useEffect(() => window.harnessDesktop?.onOpenSession?.((id) => selectSession(id)), [selectSession]);

  return (
    <main className="shell shell--desktop">
      <header className="shell__bar">
        <div className="shell__brand"><h1>Harness</h1></div>
        <DesktopContext client={client} refreshVersion={contextVersion} onWorkspaces={setWorkspaces} onModel={setModel} selectedWorkspaceId={selected?.workspace_id} />
        <div className="shell__actions">
          <button type="button" onClick={() => setProjectsOpen(true)}>Projects</button>
          <ModelSettings client={client} onSaved={refreshContext} openRequest={modelSettingsOpenRequest} />
          <Appearance />
        </div>
      </header>
      {!controller.loading && !controller.error ? (
        <Workbench
          onOpenModelSettings={() => setModelSettingsOpenRequest((request) => request + 1)}
          client={client}
          sessions={controller}
          selectedSessionId={controller.selectedSessionId}
          workspaces={workspaces}
          model={model}
          onAddProject={() => setProjectsOpen(true)}
        />
      ) : <section className="instrument" aria-label="Local agent status">
        <span className="instrument__rail" aria-hidden="true" />
        <div>
          <h2>Conversation workbench</h2>
          {controller.loading ? <p>Loading local sessions…</p> : null}
          {!controller.loading && controller.error ? <p>{controller.error}</p> : null}
          {!controller.loading && !controller.error && !controller.selectedSessionId ? (
            <>
              <p>Create your first session to begin a conversation.</p>
              {controller.mutationError ? <p role="alert">{controller.mutationError}</p> : null}
              <button type="button" onClick={() => void controller.createSession()} disabled={controller.creating}>
                {controller.creating ? "Creating session…" : "Create session"}
              </button>
            </>
          ) : null}
          {!controller.loading && !controller.error && selected ? <p>Opening {selected.title || selected.session_id}…</p> : null}
        </div>
      </section>}
      {projectsOpen ? <ProjectsPanel open onClose={() => setProjectsOpen(false)} token={session.token} workspaces={workspaces} onChanged={refreshContext} onNewSession={(workspaceId) => void controller.createSession(workspaceId)} /> : null}
    </main>
  );
}

function Status({ title, detail, reconnect }: { title: string; detail: string; reconnect?: () => void }) {
  return (
    <main className="status">
      <span className="status__marker" aria-hidden="true" />
      <p className="shell__product">Harness</p>
      <h1>{title}</h1>
      <p>{detail}</p>
      {reconnect ? <button type="button" onClick={reconnect}>Reconnect</button> : null}
    </main>
  );
}
