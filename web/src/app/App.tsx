import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { ApiClient, ApiError } from "../api/client";
import type { BrowserSession } from "../api/schema";
import {
  clearBrowserSession,
  exchangeBootstrap,
  loadBrowserSession,
} from "../auth/browserSession";
import { useSessions } from "../sessions/useSessions";
import { Workbench } from "../workbench/Workbench";
import { DesktopContext } from "./DesktopContext";
import { Appearance } from "./Appearance";
import { ModelSettings } from "./ModelSettings";
import "./app.css";

type AppState =
  | { kind: "exchanging"; fragment: string }
  | { kind: "validating"; session: BrowserSession }
  | { kind: "authenticated"; session: BrowserSession }
  | { kind: "missing" }
  | { kind: "unavailable" }
  | { kind: "revocation-uncertain" };

function initialState(): AppState {
  if (location.hash) return { kind: "exchanging", fragment: location.hash };
  const session = loadBrowserSession();
  return session ? { kind: "validating", session } : { kind: "missing" };
}

export function App({ fetcher = fetch }: { fetcher?: typeof fetch }) {
  const desktop = new URLSearchParams(location.search).get("desktop") === "1";
  const [state, setState] = useState<AppState>(initialState);
  const exchangeRef = useRef<Promise<BrowserSession> | null>(null);
  const validationRef = useRef<{ token: string; promise: Promise<unknown> } | null>(null);

  useEffect(() => {
    if (state.kind !== "exchanging") return;
    let active = true;
    exchangeRef.current ??= exchangeBootstrap(state.fragment, fetcher);
    exchangeRef.current.then(
      (session) => active && setState({ kind: "validating", session }),
      () => active && setState({ kind: "unavailable" }),
    );
    return () => {
      active = false;
    };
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
          clearBrowserSession();
          setState({ kind: "missing" });
        } else {
          setState({ kind: "unavailable" });
        }
      },
    );
    return () => {
      active = false;
    };
  }, [fetcher, state]);

  useEffect(() => {
    if (state.kind !== "authenticated") return;
    const remaining = Date.parse(state.session.expiresAt) - Date.now();
    const timer = window.setTimeout(() => {
      clearBrowserSession();
      setState({ kind: "missing" });
    }, Math.max(0, Math.min(remaining, 2_147_483_647)));
    return () => window.clearTimeout(timer);
  }, [state]);

  const onUnauthorized = useCallback(() => setState({ kind: "missing" }), []);

  async function signOut(session: BrowserSession) {
    try {
      await new ApiClient(session, fetcher).request("DELETE", "/v1/browser-sessions/current");
      clearBrowserSession();
      setState({ kind: "missing" });
    } catch {
      clearBrowserSession();
      setState({ kind: "revocation-uncertain" });
    }
  }

  if (state.kind === "exchanging" || state.kind === "validating") {
    return <Status title="Opening Harness" detail={desktop ? "Connecting to the local service…" : "Securing this tab…"} />;
  }
  if (desktop && window.harnessDesktop && ["missing", "unavailable", "revocation-uncertain"].includes(state.kind)) {
    const detail = state.kind === "revocation-uncertain"
      ? "Signed out locally. The service could not confirm revocation."
      : "Reconnect to authorize this window with the local service.";
    return <Status title="Reconnect to Harness" detail={detail} reconnect={() => window.harnessDesktop?.reconnect()} />;
  }
  if (state.kind === "unavailable") {
    return <Status title="Harness is unavailable" detail={desktop ? "Close this window and run harness desktop again." : "Start harness serve, then run harness web again."} />;
  }
  if (state.kind === "revocation-uncertain") {
    return (
      <Status
        title={desktop ? "Signed out of Harness" : "This tab is signed out"}
        detail="The server-side expiry remains authoritative because the service could not confirm revocation."
      />
    );
  }
  if (state.kind === "missing") {
    return <Status title="Open Harness from the CLI" detail={desktop ? "Close this window and run harness desktop to reconnect." : "Run harness web to authorize this tab."} />;
  }

  return <AuthenticatedShell desktop={desktop} session={state.session} fetcher={fetcher} onUnauthorized={onUnauthorized} onSignOut={signOut} />;
}

function AuthenticatedShell({
  desktop,
  session,
  fetcher,
  onUnauthorized,
  onSignOut,
}: {
  desktop: boolean;
  session: BrowserSession;
  fetcher: typeof fetch;
  onUnauthorized: () => void;
  onSignOut: (session: BrowserSession) => Promise<void>;
}) {
  const client = useMemo(() => new ApiClient(session, fetcher, onUnauthorized), [fetcher, session, onUnauthorized]);
  const controller = useSessions(client);
  const [contextVersion, setContextVersion] = useState(0);
  const refreshContext = useCallback(() => setContextVersion((version) => version + 1), []);
  const selected = controller.sessions.find(
    (item) => item.session_id === controller.selectedSessionId,
  );

  return (
    <main className={desktop ? "shell shell--desktop" : "shell"}>
      <header className="shell__bar">
        <div className="shell__brand">
          {desktop ? <h1>Harness</h1> : <>
            <p className="shell__product">Harness</p>
            <h1>Harness is ready</h1>
          </>}
        </div>
        {desktop ? <DesktopContext client={client} refreshVersion={contextVersion} /> : null}
        <div className="shell__actions">
          {desktop && window.harnessDesktop ? (
            <button type="button" onClick={() => window.harnessDesktop?.openSettings()}>Model and project settings</button>
          ) : null}
          <Appearance />
          {!desktop ? <button type="button" onClick={() => void onSignOut(session)}>Sign out this tab</button> : null}
        </div>
        {desktop && (!controller.selectedSessionId || controller.loading || controller.error) ? <ModelSettings client={client} onSaved={refreshContext} /> : null}
      </header>
      {controller.selectedSessionId && !controller.loading && !controller.error ? (
        <Workbench
          desktop={desktop}
          onModelSettingsSaved={refreshContext}
          client={client}
          sessions={controller}
          selectedSessionId={controller.selectedSessionId}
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
              <button
                type="button"
                onClick={() => void controller.createSession()}
                disabled={controller.creating}
              >
                {controller.creating ? "Creating session…" : "Create session"}
              </button>
            </>
          ) : null}
          {!controller.loading && !controller.error && selected ? <p>Opening {selected.title || selected.session_id}…</p> : null}
        </div>
        {!desktop ? <dl>
          <div><dt>Connection</dt><dd>Local</dd></div>
          <div><dt>Credential</dt><dd>Tab scoped</dd></div>
        </dl> : null}
      </section>}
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
