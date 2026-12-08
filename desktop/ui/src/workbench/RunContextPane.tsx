import type { RunView } from "../api/types";
import type { CurrentRunController } from "../runs/useCurrentRun";

export function RunContextPane({ run, currentRun }: { run: RunView | null; currentRun: CurrentRunController }) {
  return (
    <aside className="workbench__context" aria-label="Run context">
      <div className="pane-heading"><h2>Run context</h2></div>
      {run ? (
        <>
          <dl>
            <div><dt>Status</dt><dd>{run.status.replaceAll("_", " ")}</dd></div>
          </dl>
          {run.tool_calls.length > 0 && (
            <section className="run-object">
              <h3>Tools in this step</h3>
              <ul>{run.tool_calls.map((tool) => (
                <li key={tool.tool_call_id}>
                  <strong>{tool.name}</strong>
                  {" · "}{tool.approved === false ? "Denied" : tool.settled ? "Finished"
                    : tool.tool_call_id === run.pending_tool_call_id ? "Awaiting approval"
                    : tool.approved ? "Approved" : "Requested"}
                </li>
              ))}</ul>
            </section>
          )}
          {!run.terminal && <button type="button" onClick={() => void currentRun.cancel()} disabled={currentRun.busy}>Cancel run</button>}
        </>
      ) : <p>Activity appears here when you send a task.</p>}
    </aside>
  );
}
