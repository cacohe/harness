import { useState } from "react";

import type { ApiClient } from "../api/client";
import type { ArtifactView, RunView } from "../api/types";

const MAX_PREVIEW = 65_536;
const MAX_DOWNLOAD = 64 * 1_048_576;

export function ArtifactActions({ client, run, artifact }: { client: ApiClient; run: RunView; artifact: ArtifactView }) {
  const [preview, setPreview] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const params = new URLSearchParams({ session_id: run.session_id, run_id: run.run_id, submission_id: run.submission_id });
  const base = `/v1/artifacts/${encodeURIComponent(artifact.artifact_id)}`;
  const canPreview = artifact.media_type === "text/plain" || artifact.media_type === "application/json";
  const label = artifact.name || "Output artifact";

  async function showPreview() {
    setBusy(true);
    setError("");
    try {
      const response = await client.fetchResponse("GET", `${base}/content?${params}&limit=${Math.min(MAX_PREVIEW, artifact.size_bytes || 1)}`);
      if (!response.ok) throw new Error();
      const data = await response.arrayBuffer();
      if (data.byteLength > MAX_PREVIEW) throw new Error();
      setPreview(new TextDecoder("utf-8", { fatal: true }).decode(data));
    } catch {
      setError("Preview could not be loaded.");
    } finally { setBusy(false); }
  }

  async function download() {
    setBusy(true);
    setError("");
    try {
      if (artifact.size_bytes > MAX_DOWNLOAD) throw new Error();
      const response = await client.fetchResponse("GET", `${base}/download?${params}`);
      if (!response.ok) throw new Error();
      const data = await response.blob();
      if (data.size > MAX_DOWNLOAD) throw new Error();
      const url = URL.createObjectURL(data);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = Array.from(label.split(/[\\/]/).at(-1) || "artifact")
        .map((character) => character.charCodeAt(0) < 32 ? "_" : character).join("");
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
    } catch {
      setError("Artifact could not be downloaded.");
    } finally { setBusy(false); }
  }

  return <div className="artifact-actions">
    <span>{label} · {artifact.media_type} · {artifact.size_bytes.toLocaleString()} bytes</span>
    {canPreview ? <button type="button" disabled={busy} onClick={() => void showPreview()}>Preview</button> : null}
    <button type="button" disabled={busy} onClick={() => void download()}>Download</button>
    {preview !== null ? <pre aria-label={`Preview of ${label}`}>{preview}{artifact.size_bytes > MAX_PREVIEW ? "\n… Preview truncated" : ""}</pre> : null}
    {error ? <p role="alert">{error}</p> : null}
  </div>;
}
