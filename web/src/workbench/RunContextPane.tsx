import type { RunView } from "../api/types";

export function RunContextPane({ run }: { run: RunView | null }) {
  return (
    <aside className="workbench__context" aria-label="Run context">
      <div className="pane-heading"><h2>Run context</h2></div>
      <span className={`run-marker run-marker--${run?.status ?? "idle"}`} aria-hidden="true" />
      <dl>
        <div><dt>Status</dt><dd>{run?.status.replace("_", " ") ?? "Idle"}</dd></div>
        {run ? <div><dt>Run</dt><dd><code>{run.run_id.slice(0, 12)}</code></dd></div> : null}
      </dl>
      {run?.failure ? <section className="run-object run-object--failure"><h3>Failure</h3><p>{run.failure.message}</p></section> : null}
      {run?.final_artifacts.map((artifact) => (
        <section className="run-object" key={artifact.artifact_id}><h3>{artifact.name || "Artifact"}</h3><p>{artifact.media_type}</p></section>
      ))}
    </aside>
  );
}
