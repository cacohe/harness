import { act, renderHook, waitFor } from "@testing-library/react";

import { ApiClient } from "../api/client";
import type { DesktopSession } from "../api/schema";
import type { RunView } from "../api/types";
import { useCurrentRun } from "./useCurrentRun";

const credential: DesktopSession = { token: "token", expiresAt: "2099-01-01T00:00:00Z" };

function run(sessionId: string, status: RunView["status"] = "running"): RunView {
  return {
    run_id: `run-${sessionId}`,
    session_id: sessionId,
    submission_id: `submission-${sessionId}`,
    status,
    terminal: status === "completed",
    journal_version: 1,
    journal_sequence: 1,
    pending_tool_call_id: status === "waiting_approval" ? "call" : null,
    tool_calls: status === "waiting_approval" ? [{
      tool_call_id: "call",
      name: "apply_patch",
      approval_scope: "workspace",
      workspace_id: "project",
      approval_preview: { operation: "write", resource: "notes.txt" },
      requires_approval: true,
      approved: null,
      settled: false,
    }] : [],
    final_text: null,
    final_artifacts: [],
    truncated: false,
    failure: null,
  };
}

describe("useCurrentRun", () => {
  it("does not expose the prior session override after selection changes", async () => {
    const completed = run("a", "completed");
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      if (init?.method === "POST") {
        return new Response(JSON.stringify(completed), { status: 200 });
      }
      if (url === "/v1/sessions/a/run") {
        return new Response(JSON.stringify(completed), { status: 200 });
      }
      throw new Error(`unexpected URL ${String(url)}`);
    });
    const client = new ApiClient(credential, fetcher);
    const first = renderHook(() => useCurrentRun(client, "a", null, vi.fn()));
    const { result } = first;
    await act(() => result.current.submit("hello"));
    await waitFor(() => expect(result.current.run?.session_id).toBe("a"));

    first.unmount();
    const authoritative = { ...run("a", "waiting_approval"), run_id: "run-a-new" };
    const restored = renderHook(() =>
      useCurrentRun(client, "a", authoritative, vi.fn()),
    );

    expect(restored.result.current.run?.run_id).toBe("run-a-new");
  });

  it("does not restart an old session follower after selection changes", async () => {
    let releaseTimeline: (() => void) | undefined;
    const refreshTimeline = vi.fn(
      () => new Promise<void>((resolve) => { releaseTimeline = resolve; }),
    );
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      if (init?.method === "POST") {
        return new Response(JSON.stringify(run("a")), { status: 202 });
      }
      if (url === "/v1/sessions/a/run") {
        return new Response(JSON.stringify(run("a")), { status: 200 });
      }
      if (String(url).includes("/events")) {
        return new Response("", { status: 200 });
      }
      throw new Error(`unexpected URL ${String(url)}`);
    });
    const client = new ApiClient(credential, fetcher);
    const { result, unmount } = renderHook(() =>
      useCurrentRun(client, "a", null, refreshTimeline),
    );

    let submission: Promise<boolean> | undefined;
    act(() => { submission = result.current.submit("hello"); });
    await waitFor(() => expect(refreshTimeline).toHaveBeenCalled());
    unmount();
    await act(async () => {
      releaseTimeline?.();
      await submission;
    });

    expect(fetcher.mock.calls.some(([url]) => String(url).includes("/events"))).toBe(false);
  });

  it("follows a running session restored on opening the workbench", async () => {
    const completed = run("a", "completed");
    const client = new ApiClient(credential, vi.fn<typeof fetch>().mockImplementation(async (url) =>
      String(url).includes("/events")
        ? new Response("", { status: 200 })
        : new Response(JSON.stringify(completed), { status: 200 }),
    ));
    const initial = run("a");
    const refreshTimeline = vi.fn().mockResolvedValue(undefined);
    const { result } = renderHook(() => useCurrentRun(client, "a", initial, refreshTimeline));
    await waitFor(() => expect(result.current.run?.status).toBe("completed"));
    expect(refreshTimeline).toHaveBeenCalledTimes(1);
  });

  it("refreshes durable tool activity while the run is still executing", async () => {
    let streamController: ReadableStreamDefaultController<Uint8Array> | undefined;
    const stream = new ReadableStream<Uint8Array>({ start(controller) { streamController = controller; } });
    const running = { ...run("a"), journal_version: 2, journal_sequence: 4, tool_calls: [{
      tool_call_id: "call", name: "read_file", approval_scope: "workspace", workspace_id: "project",
      approval_preview: null, requires_approval: false, approved: true, settled: true,
    }] };
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url) =>
      String(url).includes("/events") ? new Response(stream) : Response.json(running));
    const refreshTimeline = vi.fn().mockResolvedValue(undefined);
    const { result, unmount } = renderHook(() => useCurrentRun(new ApiClient(credential, fetcher), "a", run("a"), refreshTimeline));
    await waitFor(() => expect(streamController).toBeDefined());
    streamController?.enqueue(new TextEncoder().encode(`id: 1\ndata: ${JSON.stringify({
      event_id: 1, kind: "tool.completed", session_id: "a", run_id: "run-a", status: "running",
      journal_version: 2, journal_sequence: 4, created_at: "2026-12-01T00:00:00Z",
    })}\n\n`));
    await waitFor(() => expect(result.current.run?.journal_sequence).toBe(4));
    await waitFor(() => expect(refreshTimeline).toHaveBeenCalled());
    unmount();
  });

  it("offers a retry after the live feed pauses", async () => {
    let recovered = false;
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url) => {
      if (String(url).includes("/events")) return new Response("");
      if (String(url).includes("/runs/")) return Response.json(run("a"));
      if (url === "/v1/sessions/a/run") return Response.json(run("a", recovered ? "completed" : "running"));
      throw new Error(`unexpected URL ${String(url)}`);
    });
    const { result } = renderHook(() => useCurrentRun(new ApiClient(credential, fetcher), "a", run("a"), vi.fn().mockResolvedValue(undefined)));
    await waitFor(() => expect(result.current.notice).toMatch(/Live updates paused/));
    recovered = true;
    await act(() => result.current.retryFollow());
    expect(result.current.notice).toBeNull();
    expect(result.current.run?.status).toBe("completed");
  });

  it("aborts an active follower when its session workbench unmounts", async () => {
    const stream: { signal?: AbortSignal } = {};
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      if (init?.method === "POST") {
        return new Response(JSON.stringify(run("a")), { status: 202 });
      }
      if (url === "/v1/sessions/a/run") {
        return new Response(JSON.stringify(run("a")), { status: 200 });
      }
      if (String(url).includes("/events")) {
        if (init?.signal) stream.signal = init.signal;
        return await new Promise<Response>(() => undefined);
      }
      throw new Error(`unexpected URL ${String(url)}`);
    });
    const client = new ApiClient(credential, fetcher);
    const { result, unmount } = renderHook(() =>
      useCurrentRun(client, "a", null, vi.fn().mockResolvedValue(undefined)),
    );

    await act(() => result.current.submit("hello"));
    await waitFor(() => expect(stream.signal).toBeDefined());
    unmount();

    expect(stream.signal?.aborted).toBe(true);
  });

  it("submits an approval decision and refreshes the timeline", async () => {
    const refreshTimeline = vi.fn().mockResolvedValue(undefined);
    let approved = false;
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      if (String(url).includes("/approvals/call") && init?.method === "POST") {
        approved = true;
        return new Response(JSON.stringify(run("a", "completed")), { status: 200 });
      }
      if (url === "/v1/sessions/a/run") {
        return new Response(JSON.stringify(run("a", approved ? "completed" : "waiting_approval")), { status: 200 });
      }
      throw new Error(`unexpected URL ${String(url)}`);
    });
    const client = new ApiClient(credential, fetcher);
    const { result } = renderHook(() =>
      useCurrentRun(client, "a", run("a", "waiting_approval"), refreshTimeline),
    );

    await act(() => result.current.decide(true));

    await waitFor(() => expect(result.current.run?.status).toBe("completed"));
    expect(refreshTimeline).toHaveBeenCalled();
    const body = JSON.parse(String(fetcher.mock.calls[0][1]?.body)) as { approved: boolean };
    expect(body).toEqual({
      session_id: "a",
      submission_id: "submission-a",
      approved: true,
    });
    expect(fetcher.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(1);
    expect(fetcher.mock.calls.some(([url]) => url === "/v1/sessions/a/run")).toBe(true);
  });
});
