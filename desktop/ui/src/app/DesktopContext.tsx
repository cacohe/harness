import { useEffect, useState } from "react";

import type { ApiClient } from "../api/client";

type Context = { model: string; workspaces: { workspace_id: string; root: string }[] };

function readContext(value: unknown): Context {
  if (typeof value !== "object" || !value || !("model" in value) || typeof value.model !== "string"
    || !("workspaces" in value) || !Array.isArray(value.workspaces)
    || !value.workspaces.every((item) => item && typeof item.workspace_id === "string" && typeof item.root === "string")) {
    throw new Error("Invalid service context");
  }
  return { model: value.model, workspaces: value.workspaces };
}

export function DesktopContext({ client, refreshVersion }: { client: ApiClient; refreshVersion: number }) {
  const [context, setContext] = useState<Context>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const abort = new AbortController();
    void client.requestDecoded("GET", "/v1/context", readContext, { signal: abort.signal }).then(
      (result) => { if (!abort.signal.aborted) { setContext(result); setFailed(false); } },
      () => { if (!abort.signal.aborted) { setContext(undefined); setFailed(true); } },
    );
    return () => abort.abort();
  }, [client, refreshVersion]);
  return (
    <div className="desktop-context" aria-label="Execution context">
      {context ? <>
        <span title={context.model}><small>Model</small> <strong>{context.model}</strong></span>
        {context.workspaces.length ? context.workspaces.map((workspace) => (
          <span key={workspace.workspace_id} title={workspace.root}><small>Project</small> <strong>{workspace.root}</strong></span>
        )) : <span>Choose a project to enable file tools.</span>}
      </> : failed ? <span>Execution context unavailable</span> : null}
    </div>
  );
}
