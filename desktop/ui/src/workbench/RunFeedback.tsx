import type { RunStatus, TimelineInteraction } from "../api/types";
import type { ApiClient } from "../api/client";
import type { CurrentRunController } from "../runs/useCurrentRun";
import { ArtifactActions } from "./ArtifactActions";

const statusLabel: Record<RunStatus, string> = {
  created: "Task queued",
  running: "Task in progress",
  waiting_approval: "Approval required",
  completed: "Task completed",
  failed: "Task failed",
  cancelled: "Task cancelled",
};

// Older journals can contain a generic model_failed code. Avoid guessing the
// cause or exposing provider text while still offering a recovery path.
const recovery = new Map<string, string>([
  ["model_credential_missing", "The provider requires a credential. Add your API key, test the connection, then send your message again."],
  ["model_connection_failed", "Harness could not reach the provider. Check the endpoint and network connection, then try again."],
  ["model_timed_out", "The provider took too long to reply. Check the connection and retry with a smaller request."],
  ["model_authentication_failed", "The provider rejected the model credential. Update the credential, test the connection, then send your message again."],
  ["model_not_found", "The provider could not find this model or endpoint. Check the model name and endpoint, test the connection, then send your message again."],
  ["model_failed", "The model request failed. Check the model settings and provider connection, then send your message again."],
  ["context_budget_exceeded", "The conversation exceeds the model’s input budget. Shorten your request or start a new session."],
  ["limit_exceeded", "The task reached its execution limit. Split your request into smaller steps and try again."],
  ["tool_failed", "A tool call failed. Review the tool activity and send a revised request."],
  ["tool_timed_out", "A tool took too long. Try a smaller operation and send the request again."],
  ["artifact_failed", "Harness could not save an artifact. Check disk space and workspace permissions, then try again."],
  ["journal_conflict", "The run changed while it was being saved. Refresh the session before sending another message."],
]);

export function RunFeedback({ currentRun, onOpenModelSettings, seenToolIds = new Set<string>(), client }: {
  currentRun: Pick<CurrentRunController, "run" | "busy" | "decide">;
  onOpenModelSettings?: () => void;
  seenToolIds?: Set<string>;
  client?: ApiClient;
}) {
  const { run } = currentRun;
  if (!run) return null;
  const pending = run.status === "waiting_approval"
    ? run.tool_calls.find((call) => call.tool_call_id === run.pending_tool_call_id)
    : null;
  const failureCode = run.failure?.code ?? "";
  const modelFailure = failureCode.startsWith("model_");
  const failed = run.status === "failed";
  return (
    <section className={`run-object run-feedback run-object--${failed ? "failure" : run.status}`} aria-label="Current task">
      <div role={failed ? "alert" : "status"}>
        <h3>{statusLabel[run.status]}</h3>
        {failed ? <p>{recovery.get(failureCode) ?? "Harness could not finish this task. Review the conversation and send your request again."}</p> : null}
      </div>
      {failed && modelFailure && <button type="button" onClick={onOpenModelSettings}>Open model settings</button>}
      {run.tool_calls.some((call) => !seenToolIds.has(call.tool_call_id)) && <div className="live-steps" aria-label="Live execution steps">
        <p className="live-steps__label">Execution steps</p>
        <ol>{run.tool_calls.filter((call) => !seenToolIds.has(call.tool_call_id)).map((call) => <li key={call.tool_call_id}>
          <span className={`live-steps__dot live-steps__dot--${call.tool_call_id === run.pending_tool_call_id ? "approval" : call.settled ? "done" : "running"}`} aria-hidden="true" />
          <span><strong>{call.name}</strong><small>{call.tool_call_id === run.pending_tool_call_id ? "Approval required" : call.approved === false ? "Denied" : call.settled ? "Finished" : "Running"}</small></span>
        </li>)}</ol>
      </div>}
      {pending ? (
        <>
          <p><strong>{pending.name}</strong> in {pending.workspace_id}</p>
          {pending.approval_preview && <dl>{Object.entries(pending.approval_preview).map(([key, value]) =>
            <div key={key}><dt>{key.replaceAll("_", " ")}</dt><dd>{value}</dd></div>
          )}</dl>}
          <div className="approval-actions">
            <button type="button" disabled={currentRun.busy} onClick={() => void currentRun.decide(true)}>Approve</button>
            <button type="button" disabled={currentRun.busy} onClick={() => void currentRun.decide(false)}>Deny</button>
          </div>
        </>
      ) : null}
      {run.final_artifacts.length > 0 && (
        <ul>{run.final_artifacts.map((artifact) =>
          <li key={artifact.artifact_id}>{client ? <ArtifactActions client={client} run={run} artifact={artifact} /> : <>{artifact.name || "Output artifact"} · {artifact.media_type} · {artifact.size_bytes.toLocaleString()} bytes</>}</li>
        )}</ul>
      )}
    </section>
  );
}

export function ToolBatch({ interaction }: {
  interaction: Extract<TimelineInteraction, { kind: "tool_batch" }>;
}) {
  return (
    <section className="interaction interaction--tools" aria-label="Tool activity">
      <h3>Tool activity</h3>
      {interaction.text ? <p>{interaction.text}</p> : null}
      <ul>{interaction.tools.map((tool) =>
        <li key={tool.tool_call_id}>
          <strong>{tool.name}</strong> <span>{tool.status}</span>
          {tool.summary && <p>{tool.summary}</p>}
          {tool.artifact_ids.length > 0 && <small>{tool.artifact_ids.length} {tool.artifact_ids.length === 1 ? "artifact" : "artifacts"}</small>}
        </li>
      )}</ul>
    </section>
  );
}
