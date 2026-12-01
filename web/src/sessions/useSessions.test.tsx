import { act, renderHook, waitFor } from "@testing-library/react";

import { ApiClient } from "../api/client";
import type { BrowserSession } from "../api/schema";
import { SELECTED_SESSION_KEY, useSessions } from "./useSessions";

const credential: BrowserSession = {
  token: "browser-token",
  expiresAt: "2099-12-01T00:00:00Z",
};

const sessionsPayload = {
  sessions: [
    {
      session_id: "session-a",
      profile_id: "default",
      title: "A",
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T01:00:00Z",
    },
    {
      session_id: "session-b",
      profile_id: "default",
      title: "B",
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T02:00:00Z",
    },
  ],
};

function json(value: unknown): Response {
  return new Response(JSON.stringify(value), { status: 200 });
}

describe("useSessions", () => {
  it("loads sessions and tasks once, selects deterministically, and stores only the id", async () => {
    localStorage.setItem(SELECTED_SESSION_KEY, "session-a");
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url) => {
      if (String(url).startsWith("/v1/sessions?")) return json(sessionsPayload);
      if (String(url).startsWith("/v1/tasks?")) {
        return json({
          tasks: [
            {
              session_id: "session-b",
              run_id: "run-b",
              submission_id: "submission-b",
              status: "waiting_approval",
            },
          ],
          next_cursor: null,
        });
      }
      return json(null);
    });
    const client = new ApiClient(credential, fetcher);

    const { result } = renderHook(() => useSessions(client));

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.selectedSessionId).toBe("session-b");
    expect(localStorage.getItem(SELECTED_SESSION_KEY)).toBe("session-b");
    expect(Object.keys(localStorage)).toEqual([SELECTED_SESSION_KEY]);
    expect(fetcher.mock.calls.filter(([url]) => String(url).startsWith("/v1/sessions?"))).toHaveLength(1);
    expect(fetcher.mock.calls.filter(([url]) => String(url).startsWith("/v1/tasks?"))).toHaveLength(1);
  });

  it("aborts a stale current-run request when selection changes", async () => {
    let staleSignal: AbortSignal | null = null;
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      if (String(url).startsWith("/v1/sessions?")) return json(sessionsPayload);
      if (String(url).startsWith("/v1/tasks?")) return json({ tasks: [], next_cursor: null });
      if (url === "/v1/sessions/session-b/run") {
        staleSignal = init?.signal ?? null;
        return await new Promise<Response>(() => undefined);
      }
      if (url === "/v1/sessions/session-a/run") return json(null);
      throw new Error(`unexpected URL ${String(url)}`);
    });
    const client = new ApiClient(credential, fetcher);

    const { result } = renderHook(() => useSessions(client));
    await waitFor(() => expect(result.current.selectedSessionId).toBe("session-b"));
    await waitFor(() => expect(staleSignal).not.toBeNull());

    act(() => result.current.selectSession("session-a"));

    await waitFor(() => expect(staleSignal?.aborted).toBe(true));
    await waitFor(() => expect(result.current.selectedSessionId).toBe("session-a"));
    expect(localStorage.getItem(SELECTED_SESSION_KEY)).toBe("session-a");
  });
});
