import { decodeRunEvent, type RunEvent } from "./types";
import type { ApiClient } from "./client";
import { decodeRunView, type RunView } from "./types";

const MAX_EVENT_BYTES = 1_048_576;

export async function parseSseStream(
  stream: ReadableStream<Uint8Array>,
  onEvent: (event: RunEvent) => void,
): Promise<string | null> {
  const reader = stream.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  const size = new TextEncoder();
  let buffer = "";
  let data: string[] = [];
  let eventId: string | null = null;
  let frameBytes = 0;
  let cursor: string | null = null;

  function line(value: string) {
    if (value === "") {
      if (data.length > 0 && eventId !== null && eventId !== cursor) {
        const parsed = decodeRunEvent(JSON.parse(data.join("\n")));
        onEvent(parsed);
        cursor = eventId;
      }
      data = [];
      eventId = null;
      frameBytes = 0;
      return;
    }
    frameBytes += size.encode(value).byteLength;
    if (frameBytes > MAX_EVENT_BYTES) throw new Error("SSE event is too large.");
    if (value.startsWith(":")) return;
    const separator = value.indexOf(":");
    const field = separator < 0 ? value : value.slice(0, separator);
    let content = separator < 0 ? "" : value.slice(separator + 1);
    if (content.startsWith(" ")) content = content.slice(1);
    if (field === "data") data.push(content);
    if (field === "id" && /^[0-9]{1,19}$/.test(content)) eventId = content;
  }

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    while (true) {
      const ending = nextLineEnding(buffer);
      if (!ending) break;
      line(buffer.slice(0, ending.index));
      buffer = buffer.slice(ending.index + ending.length);
    }
  }
  buffer += decoder.decode();
  while (true) {
    const ending = nextLineEnding(buffer);
    if (!ending) break;
    line(buffer.slice(0, ending.index));
    buffer = buffer.slice(ending.index + ending.length);
  }
  return cursor;
}

function nextLineEnding(value: string): { index: number; length: number } | null {
  for (let index = 0; index < value.length; index += 1) {
    if (value[index] === "\n") return { index, length: 1 };
    if (value[index] === "\r") {
      if (index + 1 === value.length) return null;
      return { index, length: value[index + 1] === "\n" ? 2 : 1 };
    }
  }
  return null;
}

export type RunIdentity = {
  sessionId: string;
  runId: string;
  submissionId: string;
};

export async function followRun(
  client: ApiClient,
  identity: RunIdentity,
  cursor: string | null,
  signal: AbortSignal,
  onProjection?: (run: RunView) => void,
): Promise<RunView> {
  let nextCursor = cursor;
  let latestVersion = -1;
  let latestSequence = -1;
  let deliveredVersion = -1;
  let deliveredSequence = -1;
  let refreshTask: Promise<void> | null = null;
  let refreshTimer: ReturnType<typeof setTimeout> | null = null;
  const runPath = `/v1/runs/${encodeURIComponent(identity.runId)}?${new URLSearchParams({ session_id: identity.sessionId, submission_id: identity.submissionId })}`;
  async function refreshProjection() {
    if (refreshTask || signal.aborted || !onProjection) return;
    const version = latestVersion;
    const sequence = latestSequence;
    refreshTask = (async () => {
      const projection = await client.requestDecoded("GET", runPath, decodeRunView, { signal });
      if (projection && projection.run_id === identity.runId && !signal.aborted
        && (projection.journal_version > deliveredVersion || projection.journal_version === deliveredVersion && projection.journal_sequence > deliveredSequence)) {
        deliveredVersion = projection.journal_version;
        deliveredSequence = projection.journal_sequence;
        onProjection(projection);
      }
    })().catch(() => { /* The final reconciliation below remains authoritative. */ }).finally(() => {
      refreshTask = null;
      if (latestVersion > version || latestVersion === version && latestSequence > sequence) scheduleRefresh();
    });
    await refreshTask;
  }
  function scheduleRefresh() {
    if (refreshTimer || !onProjection) return;
    refreshTimer = setTimeout(() => { refreshTimer = null; void refreshProjection(); }, 80);
  }
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const query = new URLSearchParams({
      session_id: identity.sessionId,
      submission_id: identity.submissionId,
    });
    const headers = new Headers({ Accept: "text/event-stream" });
    if (nextCursor) headers.set("Last-Event-ID", nextCursor);
    const response = await client.fetchResponse(
      "GET",
      `/v1/runs/${encodeURIComponent(identity.runId)}/events?${query}`,
      { headers, signal },
    );
    if (!response.ok || !response.body) throw new Error("Run event stream failed.");
    nextCursor = await parseSseStream(response.body, (event) => {
      if (event.run_id !== identity.runId || event.session_id !== identity.sessionId) return;
      if (event.journal_version < latestVersion || event.journal_version === latestVersion && event.journal_sequence <= latestSequence) return;
      latestVersion = event.journal_version;
      latestSequence = event.journal_sequence;
      scheduleRefresh();
    });
    if (refreshTimer) { clearTimeout(refreshTimer); refreshTimer = null; }
    await refreshProjection();
    if (refreshTask) await refreshTask;
    const run = await client.requestDecoded(
      "GET",
      `/v1/runs/${encodeURIComponent(identity.runId)}?${query}`,
      decodeRunView,
      { signal },
    );
    if (!run) throw new Error("Run projection disappeared.");
    if (run.terminal || run.status === "waiting_approval") return run;
  }
  const run = await client.requestDecoded(
    "GET",
    `/v1/sessions/${encodeURIComponent(identity.sessionId)}/run`,
    decodeRunView,
    { signal },
  );
  if (!run) throw new Error("Run projection disappeared.");
  if (run.terminal || run.status === "waiting_approval") return run;
  throw new Error("Live updates paused.");
}
