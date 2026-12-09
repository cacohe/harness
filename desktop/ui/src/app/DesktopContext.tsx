import { useEffect, useState } from "react";

import type { ApiClient } from "../api/client";

export type WorkspaceView = { workspace_id: string; root: string };
type Context = { model: string; workspaces: WorkspaceView[] };

function readContext(value: unknown): Context {
  if (typeof value !== "object" || !value || !("model" in value) || typeof value.model !== "string"
    || !("workspaces" in value) || !Array.isArray(value.workspaces)
    || !value.workspaces.every((item) => item && typeof item.workspace_id === "string" && typeof item.root === "string")) {
    throw new Error("Invalid service context");
  }
  return { model: value.model, workspaces: value.workspaces };
}

export function DesktopContext({ client, refreshVersion, onWorkspaces, onModel, selectedWorkspaceId }: { client: ApiClient; refreshVersion: number; onWorkspaces?: (workspaces: WorkspaceView[]) => void; onModel?: (model: string) => void; selectedWorkspaceId?: string | null }) {
  const [context, setContext] = useState<Context>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const abort = new AbortController();
    void client.requestDecoded("GET", "/v1/context", readContext, { signal: abort.signal }).then(
      (result) => { if (!abort.signal.aborted) { setContext(result); setFailed(false); onWorkspaces?.(result.workspaces); onModel?.(result.model); } },
      () => { if (!abort.signal.aborted) { setContext(undefined); setFailed(true); onWorkspaces?.([]); } },
    );
    return () => abort.abort();
  }, [client, refreshVersion, onWorkspaces, onModel]);
  const active = context?.workspaces.find((item) => item.workspace_id === selectedWorkspaceId);
  return (
    <div className="desktop-context" aria-label="Execution context">
      {context ? <>
        <span title={context.model}><small>Model</small> <strong>{context.model}</strong></span>
        {active ? <span title={active.root}><small>Project</small> <strong>{active.root}</strong></span>
          : selectedWorkspaceId ? <span>Project unavailable</span>
          : context.workspaces.length === 1 ? <span title={context.workspaces[0].root}><small>Project</small> <strong>{context.workspaces[0].root}</strong></span>
          : context.workspaces.length ? <span>{context.workspaces.length} projects</span>
          : <span>Choose a project to enable file tools.</span>}
      </> : failed ? <span>Execution context unavailable</span> : null}
    </div>
  );
}
