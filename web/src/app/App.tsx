import { useEffect, useMemo, useRef, useState } from "react";

import { ApiClient, ApiError } from "../api/client";
import type { BrowserSession } from "../api/schema";
import {
  clearBrowserSession,
  exchangeBootstrap,
  loadBrowserSession,
} from "../auth/browserSession";
import { useSessions } from "../sessions/useSessions";
import { Workbench } from "../workbench/Workbench";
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

  return <AuthenticatedShell desktop={desktop} session={state.session} fetcher={fetcher} onSignOut={signOut} />;
}

function AuthenticatedShell({
  desktop,
  session,
  fetcher,
  onSignOut,
}: {
  desktop: boolean;
  session: BrowserSession;
  fetcher: typeof fetch;
  onSignOut: (session: BrowserSession) => Promise<void>;
}) {
  const client = useMemo(() => new ApiClient(session, fetcher), [fetcher, session]);
  const controller = useSessions(client);
  const selected = controller.sessions.find(
    (item) => item.session_id === controller.selectedSessionId,
  );

  return (
    <main className={desktop ? "shell shell--desktop" : "shell"}>
      <header className="shell__bar">
        <div>
          {desktop ? <h1>Harness</h1> : <>
            <p className="shell__product">Harness</p>
            <h1>Harness is ready</h1>
          </>}
        </div>
        <div className="shell__actions">
          {desktop && (!controller.selectedSessionId || controller.loading || controller.error) && (
            <ModelSettings client={client} />
          )}
          <button type="button" onClick={() => void onSignOut(session)}>
            {desktop ? "Sign out" : "Sign out this tab"}
          </button>
        </div>
      </header>
      {controller.selectedSessionId && !controller.loading && !controller.error ? (
        <Workbench
          desktop={desktop}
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

function Status({ title, detail }: { title: string; detail: string }) {
  return (
    <main className="status">
      <span className="status__marker" aria-hidden="true" />
      <p className="shell__product">Harness</p>
      <h1>{title}</h1>
      <p>{detail}</p>
    </main>
  );
}
