import { useEffect, useState } from "react";

import { ApiClient } from "../api/client";
import type { BrowserSession } from "../api/schema";
import {
  clearBrowserSession,
  exchangeBootstrap,
  loadBrowserSession,
} from "../auth/browserSession";
import "./app.css";

type AppState =
  | { kind: "exchanging" }
  | { kind: "authenticated"; session: BrowserSession }
  | { kind: "missing" }
  | { kind: "unavailable" }
  | { kind: "revocation-uncertain" };

function initialState(): AppState {
  if (location.hash) return { kind: "exchanging" };
  const session = loadBrowserSession();
  return session ? { kind: "authenticated", session } : { kind: "missing" };
}

export function App({ fetcher = fetch }: { fetcher?: typeof fetch }) {
  const [state, setState] = useState<AppState>(initialState);

  useEffect(() => {
    if (state.kind !== "exchanging") return;
    let active = true;
    exchangeBootstrap(location.hash, fetcher).then(
      (session) => active && setState({ kind: "authenticated", session }),
      () => active && setState({ kind: "unavailable" }),
    );
    return () => {
      active = false;
    };
  }, [fetcher, state.kind]);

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

  if (state.kind === "exchanging") return <Status title="Opening Harness" detail="Securing this tab…" />;
  if (state.kind === "unavailable") {
    return <Status title="Harness is unavailable" detail="Start harness serve, then run harness web again." />;
  }
  if (state.kind === "revocation-uncertain") {
    return (
      <Status
        title="This tab is signed out"
        detail="The server-side expiry remains authoritative because the service could not confirm revocation."
      />
    );
  }
  if (state.kind === "missing") {
    return <Status title="Open Harness from the CLI" detail="Run harness web to authorize this tab." />;
  }

  return (
    <main className="shell">
      <header className="shell__bar">
        <div>
          <p className="shell__product">Harness</p>
          <h1>Harness is ready</h1>
        </div>
        <button type="button" onClick={() => void signOut(state.session)}>
          Sign out this tab
        </button>
      </header>
      <section className="instrument" aria-label="Local agent status">
        <span className="instrument__rail" aria-hidden="true" />
        <div>
          <h2>Conversation workbench</h2>
          <p>Your local session is secured. Conversation controls arrive in the next implementation slice.</p>
        </div>
        <dl>
          <div><dt>Connection</dt><dd>Local</dd></div>
          <div><dt>Credential</dt><dd>Tab scoped</dd></div>
        </dl>
      </section>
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
