import { ApiClient } from "./client";
import { followRun, parseSseStream } from "./sse";

function stream(...chunks: Uint8Array[]): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controller) {
      chunks.forEach((chunk) => controller.enqueue(chunk));
      controller.close();
    },
  });
}

const encoder = new TextEncoder();
const event = {
  event_id: 1,
  kind: "run.updated",
  session_id: "session",
  run_id: "run",
  status: "running",
  journal_version: 2,
  journal_sequence: 3,
  created_at: "2026-12-01T00:00:00Z",
};

describe("parseSseStream", () => {
  it("handles UTF-8 chunk splits, CRLF, comments, unknown fields, and complete cursor advancement", async () => {
    const source = `: keepalive\r\nid: 1\r\nevent: run.updated\r\nunknown: ignored\r\ndata: ${JSON.stringify({ ...event, kind: "run.更" })}\r\n\r\nid: 2\ndata: {"event_id":2,\ndata: "kind":"run.done","session_id":"session","run_id":"run","status":"completed","journal_version":3,"journal_sequence":4,"created_at":"2026-12-01T00:00:01Z"}\n\n`;
    const bytes = encoder.encode(source);
    const split = bytes.indexOf(0xe6) + 1;
    const received: string[] = [];

    const cursor = await parseSseStream(
      stream(bytes.slice(0, split), bytes.slice(split)),
      (item) => received.push(item.kind),
    );

    expect(received).toEqual(["run.更", "run.done"]);
    expect(cursor).toBe("2");
  });

  it("ignores duplicate ids and an incomplete final frame", async () => {
    const first = `id: 1\ndata: ${JSON.stringify(event)}\n\n`;
    const duplicate = `id: 1\ndata: ${JSON.stringify(event)}\n\n`;
    const incomplete = `id: 2\ndata: ${JSON.stringify({ ...event, event_id: 2 })}`;
    const received = vi.fn();

    const cursor = await parseSseStream(stream(encoder.encode(first + duplicate + incomplete)), received);

    expect(received).toHaveBeenCalledTimes(1);
    expect(cursor).toBe("1");
  });

  it("rejects an oversized event before delivery", async () => {
    const oversized = `id: 1\ndata: ${"x".repeat(1_048_577)}\n\n`;
    await expect(parseSseStream(stream(encoder.encode(oversized)), vi.fn())).rejects.toThrow(
      "too large",
    );
  });
});

it("returns a pending approval on the first settled stream", async () => {
  const pending = {
    run_id: "run", session_id: "session", submission_id: "submission",
    status: "waiting_approval", terminal: false, journal_version: 1, journal_sequence: 1,
    pending_tool_call_id: "call", tool_calls: [], final_text: null, final_artifacts: [],
    truncated: false, failure: null,
  };
  const fetcher = vi.fn<typeof fetch>()
    .mockResolvedValueOnce(new Response(stream()))
    .mockResolvedValueOnce(new Response(JSON.stringify(pending)));
  const client = new ApiClient({ token: "token", expiresAt: "2099-01-01T00:00:00Z" }, fetcher);
  const identity = { runId: "run", sessionId: "session", submissionId: "submission" };
  expect(await followRun(client, identity, null, new AbortController().signal)).toEqual(pending);
  expect(fetcher).toHaveBeenCalledTimes(2);
});

it("publishes increasing live projections before the stream settles", async () => {
  let controller: ReadableStreamDefaultController<Uint8Array> | undefined;
  const source = new ReadableStream<Uint8Array>({ start(value) { controller = value; } });
  const projection = {
    run_id: "run", session_id: "session", submission_id: "submission", status: "running", terminal: false,
    journal_version: 2, journal_sequence: 3, pending_tool_call_id: null, tool_calls: [], final_text: null,
    final_artifacts: [], truncated: false, failure: null,
  };
  const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url) =>
    String(url).includes("/events") ? new Response(source) : Response.json({ ...projection, status: "completed", terminal: true, journal_version: 3 }));
  const client = new ApiClient({ token: "token", expiresAt: "2099-01-01T00:00:00Z" }, fetcher);
  const delivered = vi.fn();
  const pending = followRun(client, { runId: "run", sessionId: "session", submissionId: "submission" }, null, new AbortController().signal, delivered);
  controller?.enqueue(encoder.encode(`id: 1\ndata: ${JSON.stringify(event)}\n\n`));
  await vi.waitFor(() => expect(delivered).toHaveBeenCalledOnce());
  controller?.enqueue(encoder.encode(`id: 2\ndata: ${JSON.stringify({ ...event, event_id: 2, journal_version: 1 })}\n\n`));
  controller?.close();
  expect((await pending).status).toBe("completed");
  expect(delivered).toHaveBeenCalledOnce();
});

it("reports a paused live feed when three closed streams leave the run active", async () => {
  const running = {
    run_id: "run", session_id: "session", submission_id: "submission", status: "running", terminal: false,
    journal_version: 2, journal_sequence: 3, pending_tool_call_id: null, tool_calls: [], final_text: null,
    final_artifacts: [], truncated: false, failure: null,
  };
  const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url) =>
    String(url).includes("/events") ? new Response(stream()) : Response.json(running));
  const client = new ApiClient({ token: "token", expiresAt: "2099-01-01T00:00:00Z" }, fetcher);
  await expect(followRun(client, { runId: "run", sessionId: "session", submissionId: "submission" }, null, new AbortController().signal)).rejects.toThrow("Live updates paused");
  expect(fetcher.mock.calls.filter(([url]) => String(url).includes("/events"))).toHaveLength(3);
});
