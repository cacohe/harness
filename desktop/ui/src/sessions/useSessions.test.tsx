import { act, renderHook, waitFor } from "@testing-library/react";

import { ApiClient } from "../api/client";
import type { DesktopSession } from "../api/schema";
import { SELECTED_SESSION_KEY, useSessions } from "./useSessions";

const credential: DesktopSession = {
  token: "desktop-token",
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
      workspace_id: null,
      pinned: false,
    },
    {
      session_id: "session-b",
      profile_id: "default",
      title: "B",
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T02:00:00Z",
      workspace_id: null,
      pinned: false,
    },
  ],
};

function json(value: unknown): Response {
  return new Response(JSON.stringify(value), { status: 200 });
}

describe("useSessions", () => {
  it("requeries the current page after rename and pin changes", async () => {
    const records = sessionsPayload.sessions.map((item) => ({ ...item }));
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      const path = String(url);
      if (path.startsWith("/v1/tasks?")) return json({ tasks: [], next_cursor: null });
      if (path.endsWith("/run")) return json(null);
      if (path.startsWith("/v1/sessions?") && init?.method === "GET") {
        const parameters = new URL(path, "http://local").searchParams;
        const query = parameters.get("q")?.toLowerCase();
        const matching = records.filter((item) => !query || item.title.toLowerCase().includes(query));
        const ordered = matching.sort((a, b) => Number(b.pinned) - Number(a.pinned)
          || (parameters.get("sort") === "title" ? a.title.localeCompare(b.title) : b.updated_at.localeCompare(a.updated_at)));
        return json({ sessions: ordered });
      }
      if (path.startsWith("/v1/sessions/session-") && init?.method === "PATCH") {
        const id = path.split("/").at(-1);
        const item = records.find((record) => record.session_id === id)!;
        Object.assign(item, JSON.parse(String(init.body)));
        return json(item);
      }
      throw new Error(`unexpected URL ${path}`);
    });
    const client = new ApiClient(credential, fetcher);
    const { result } = renderHook(() => useSessions(client));
    await waitFor(() => expect(result.current.sessions).toHaveLength(2));
    act(() => result.current.setSort("title"));
    await waitFor(() => expect(result.current.sort).toBe("title"));
    await act(() => result.current.renameSession("session-b", "0 First"));
    expect(result.current.sessions.map((item) => item.session_id)).toEqual(["session-b", "session-a"]);
    await act(() => result.current.pinSession("session-a", true));
    expect(result.current.sessions.map((item) => item.session_id)).toEqual(["session-a", "session-b"]);
    act(() => result.current.setQuery("0 First"));
    await waitFor(() => expect(result.current.sessions.map((item) => item.session_id)).toEqual(["session-b"]));
    await act(() => result.current.renameSession("session-b", "No longer matching"));
    expect(result.current.sessions).toEqual([]);
    expect(result.current.selectedSession?.title).toBe("No longer matching");
  });

  it("opens a session outside the currently loaded page", async () => {
    const unseen = { ...sessionsPayload.sessions[0], session_id: "session-unseen" };
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url) => {
      if (String(url).startsWith("/v1/sessions?")) return json({ sessions: [] });
      if (String(url).startsWith("/v1/tasks?")) return json({ tasks: [], next_cursor: null });
      if (url === "/v1/sessions/session-unseen") return json(unseen);
      if (url === "/v1/sessions/session-unseen/run") return json(null);
      throw new Error(`unexpected URL ${String(url)}`);
    });
    const client = new ApiClient(credential, fetcher);
    const { result } = renderHook(() => useSessions(client));
    await waitFor(() => expect(result.current.loading).toBe(false));
    act(() => result.current.selectSession("session-unseen"));
    await waitFor(() => expect(result.current.selectedSessionId).toBe("session-unseen"));
    expect(result.current.sessions[0].session_id).toBe("session-unseen");
  });
  it("searches the server and keeps archive and rename actions durable", async () => {
    const first = sessionsPayload.sessions[0];
    let second = sessionsPayload.sessions[1];
    let secondArchived = false;
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      const path = String(url);
      if (path.startsWith("/v1/tasks?")) return json({ tasks: [], next_cursor: null });
      if (path.startsWith("/v1/sessions?") && path.includes("q=needle")) return json({ sessions: [first] });
      if (path.startsWith("/v1/sessions?")) {
        return json({ sessions: secondArchived ? [first] : [second, first] });
      }
      if (path === "/v1/sessions/session-b" && init?.method === "PATCH") {
        second = { ...second, title: "Renamed" };
        return json(second);
      }
      if (path === "/v1/sessions/session-b/archive" && init?.method === "POST") {
        secondArchived = true;
        return new Response(null, { status: 204 });
      }
      if (path.endsWith("/run")) return json(null);
      throw new Error(`unexpected URL ${path}`);
    });
    const client = new ApiClient(credential, fetcher);
    const { result } = renderHook(() => useSessions(client));
    await waitFor(() => expect(result.current.loading).toBe(false));
    await act(() => result.current.renameSession("session-b", "Renamed"));
    expect(result.current.sessions[0].title).toBe("Renamed");
    await act(() => result.current.archiveSession("session-b"));
    expect(result.current.sessions.map((item) => item.session_id)).toEqual(["session-a"]);
    expect(result.current.selectedSessionId).toBe("session-a");
    act(() => result.current.setQuery("needle"));
    await waitFor(() => expect(fetcher.mock.calls.some(([url]) => String(url).includes("q=needle"))).toBe(true));
  });

  it("keeps selected metadata during search and clears selection on view change", async () => {
    const active = sessionsPayload.sessions[0];
    const archived = sessionsPayload.sessions[1];
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url) => {
      const path = String(url);
      if (path.startsWith("/v1/tasks?")) return json({ tasks: [], next_cursor: null });
      if (path.includes("archived=true")) return json({ sessions: [archived] });
      if (path.includes("q=missing")) return json({ sessions: [] });
      if (path.startsWith("/v1/sessions?")) return json({ sessions: [active] });
      if (path.endsWith("/run")) return json(null);
      throw new Error(`unexpected URL ${path}`);
    });
    const client = new ApiClient(credential, fetcher);
    const { result } = renderHook(() => useSessions(client));
    await waitFor(() => expect(result.current.selectedSession?.session_id).toBe("session-a"));
    act(() => result.current.setQuery("missing"));
    await waitFor(() => expect(result.current.sessions).toHaveLength(0));
    expect(result.current.selectedSession?.session_id).toBe("session-a");
    act(() => result.current.setView("archived"));
    await waitFor(() => expect(result.current.sessions[0]?.session_id).toBe("session-b"));
    expect(result.current.selectedSessionId).toBeNull();
    expect(result.current.selectedSession).toBeNull();
    expect(localStorage.getItem(SELECTED_SESSION_KEY)).toBeNull();

    act(() => result.current.selectSession("session-b"));
    await waitFor(() => expect(result.current.selectedSession?.session_id).toBe("session-b"));
    expect(result.current.selectedSession?.archived).toBe(true);
  });

  it("clears the prior page while a different session view is loading", async () => {
    const active = Array.from({ length: 128 }, (_, index) => ({
      ...sessionsPayload.sessions[0],
      session_id: `active-${index}`,
    }));
    let resolveArchived: ((response: Response) => void) | undefined;
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url) => {
      const path = String(url);
      if (path.startsWith("/v1/tasks?")) return json({ tasks: [], next_cursor: null });
      if (path.includes("archived=true")) {
        return await new Promise<Response>((resolve) => { resolveArchived = resolve; });
      }
      if (path.startsWith("/v1/sessions?")) return json({ sessions: active });
      if (path.endsWith("/run")) return json(null);
      throw new Error(`unexpected URL ${path}`);
    });
    const client = new ApiClient(credential, fetcher);
    const { result } = renderHook(() => useSessions(client));
    await waitFor(() => expect(result.current.sessions).toHaveLength(128));
    expect(result.current.hasMore).toBe(true);

    act(() => result.current.setView("archived"));

    expect(result.current.sessions).toEqual([]);
    expect(result.current.hasMore).toBe(false);
    await waitFor(() => expect(resolveArchived).toBeTypeOf("function"));
    expect(result.current.sessions).toEqual([]);
    expect(result.current.hasMore).toBe(false);
    act(() => resolveArchived?.(json({ sessions: [sessionsPayload.sessions[1]] })));
    await waitFor(() => expect(result.current.sessions[0]?.session_id).toBe("session-b"));
  });

  it("does not apply a late archive result to the archived view", async () => {
    const archived = { ...sessionsPayload.sessions[0], session_id: "already-archived" };
    let archiveFinished = false;
    let archivedFetches = 0;
    let finishArchive: (() => void) | undefined;
    let archiveRequest: Promise<void> | undefined;
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      const path = String(url);
      if (path.startsWith("/v1/tasks?")) return json({ tasks: [], next_cursor: null });
      if (path === "/v1/sessions/session-b/archive" && init?.method === "POST") {
        return await new Promise<Response>((resolve) => {
          finishArchive = () => {
            archiveFinished = true;
            resolve(new Response(null, { status: 204 }));
          };
        });
      }
      if (path.includes("archived=true")) {
        archivedFetches += 1;
        if (archivedFetches === 1) return await new Promise<Response>(() => undefined);
        return json({ sessions: archiveFinished ? [archived, sessionsPayload.sessions[1]] : [archived] });
      }
      if (path.startsWith("/v1/sessions?")) return json(sessionsPayload);
      if (path.endsWith("/run")) return json(null);
      throw new Error(`unexpected URL ${path}`);
    });
    const client = new ApiClient(credential, fetcher);
    const { result } = renderHook(() => useSessions(client));
    await waitFor(() => expect(result.current.selectedSessionId).toBe("session-b"));

    act(() => { archiveRequest = result.current.archiveSession("session-b"); });
    await waitFor(() => expect(finishArchive).toBeTypeOf("function"));
    act(() => result.current.setView("archived"));
    await waitFor(() => expect(archivedFetches).toBe(1));
    expect(result.current.sessions).toEqual([]);
    await act(async () => {
      finishArchive?.();
      await archiveRequest;
    });
    await waitFor(() => expect(result.current.sessions.map((session) => session.session_id)).toEqual([
      "already-archived",
      "session-b",
    ]));
    expect(result.current.sessions.every((session) => session.archived)).toBe(true);
    expect(result.current.view).toBe("archived");
    expect(result.current.selectedSessionId).toBeNull();

    act(() => result.current.selectSession("session-b"));
    await waitFor(() => expect(result.current.selectedSessionId).toBe("session-b"));
    const beforeSearch = result.current.sessions;
    act(() => result.current.setQuery("B"));
    await waitFor(() => expect(fetcher.mock.calls.some(([url]) => String(url).includes("q=B"))).toBe(true));
    await waitFor(() => expect(result.current.sessions).not.toBe(beforeSearch));
    expect(result.current.selectedSessionId).toBe("session-b");
  });

  it("preserves loaded active pages after archiving a conversation", async () => {
    const active = Array.from({ length: 130 }, (_, index) => ({
      ...sessionsPayload.sessions[0],
      session_id: `active-${index}`,
    }));
    let archivedId: string | null = null;
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      const path = String(url);
      const parsed = new URL(path, "http://local");
      if (path.startsWith("/v1/tasks?")) return json({ tasks: [], next_cursor: null });
      if (path === "/v1/sessions/active-0/archive" && init?.method === "POST") {
        archivedId = "active-0";
        return new Response(null, { status: 204 });
      }
      if (path.startsWith("/v1/sessions?")) {
        const visible = active.filter((session) => session.session_id !== archivedId);
        return json({ sessions: parsed.searchParams.has("before") ? visible.slice(128) : visible.slice(0, 128) });
      }
      if (path.endsWith("/run")) return json(null);
      throw new Error(`unexpected URL ${path}`);
    });
    const client = new ApiClient(credential, fetcher);
    const { result } = renderHook(() => useSessions(client));
    await waitFor(() => expect(result.current.sessions).toHaveLength(128));
    await act(() => result.current.loadMore());
    expect(result.current.sessions).toHaveLength(130);

    await act(() => result.current.archiveSession("active-0"));

    expect(result.current.sessions).toHaveLength(129);
    expect(result.current.sessions.some((session) => session.session_id === "active-129")).toBe(true);
    expect(result.current.sessions.some((session) => session.session_id === "active-0")).toBe(false);
  });

  it("accepts a later active response when another client restores a locally archived session", async () => {
    let archived = false;
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      const path = String(url);
      if (path.startsWith("/v1/tasks?")) return json({ tasks: [], next_cursor: null });
      if (path === "/v1/sessions/session-b/archive" && init?.method === "POST") {
        archived = true;
        return new Response(null, { status: 204 });
      }
      if (path.startsWith("/v1/sessions?")) {
        return json({ sessions: archived ? [sessionsPayload.sessions[0]] : sessionsPayload.sessions });
      }
      if (path.endsWith("/run")) return json(null);
      throw new Error(`unexpected URL ${path}`);
    });
    const client = new ApiClient(credential, fetcher);
    const { result } = renderHook(() => useSessions(client));
    await waitFor(() => expect(result.current.sessions).toHaveLength(2));

    await act(() => result.current.archiveSession("session-b"));
    expect(result.current.sessions.map((session) => session.session_id)).toEqual(["session-a"]);

    archived = false;
    act(() => result.current.setQuery("restored-elsewhere"));

    await waitFor(() => expect(fetcher.mock.calls.some(([url]) => String(url).includes("q=restored-elsewhere"))).toBe(true));
    await waitFor(() => expect(result.current.sessions.map((session) => session.session_id)).toEqual([
      "session-a",
      "session-b",
    ]));
  });

  it("isolates a restored session when returning to the active view", async () => {
    const archived = sessionsPayload.sessions.map((session) => ({ ...session }));
    const run = {
      run_id: "run-b",
      session_id: "session-b",
      submission_id: "submission-b",
      status: "completed" as const,
      terminal: true,
      journal_version: 1,
      journal_sequence: 1,
      pending_tool_call_id: null,
      tool_calls: [],
      final_text: "Done",
      final_artifacts: [],
      truncated: false,
      failure: null,
    };
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      const path = String(url);
      if (path.startsWith("/v1/tasks?")) return json({ tasks: [], next_cursor: null });
      if (path === "/v1/sessions/session-b/restore" && init?.method === "POST") {
        return new Response(null, { status: 204 });
      }
      if (path === "/v1/sessions/session-b/run") return json(run);
      if (path.includes("archived=true")) return json({ sessions: archived });
      if (path.startsWith("/v1/sessions?")) return json({ sessions: [] });
      if (path.endsWith("/run")) return json(null);
      throw new Error(`unexpected URL ${path}`);
    });
    const client = new ApiClient(credential, fetcher);
    const { result } = renderHook(() => useSessions(client));
    await waitFor(() => expect(result.current.loading).toBe(false));
    act(() => result.current.setView("archived"));
    await waitFor(() => expect(result.current.sessions).toHaveLength(2));
    act(() => result.current.selectSession("session-b"));
    await waitFor(() => expect(result.current.currentRun?.run_id).toBe("run-b"));
    act(() => result.current.setQuery("needle"));
    await waitFor(() => expect(result.current.query).toBe("needle"));

    await act(() => result.current.restoreSession("session-b"));

    expect(result.current.view).toBe("active");
    expect(result.current.sessions).toEqual([{ ...sessionsPayload.sessions[1], archived: false }]);
    expect(result.current.selectedSessionId).toBe("session-b");
    expect(result.current.hasMore).toBe(false);
    expect(result.current.query).toBe("needle");
    expect(result.current.currentRun?.run_id).toBe("run-b");
  });

  it("isolates a newly created session when leaving the archived view", async () => {
    const created = { ...sessionsPayload.sessions[0], session_id: "session-new" };
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      const path = String(url);
      if (path.startsWith("/v1/tasks?")) return json({ tasks: [], next_cursor: null });
      if (path === "/v1/sessions" && init?.method === "POST") return json(created);
      if (path.includes("archived=true")) return json(sessionsPayload);
      if (path.startsWith("/v1/sessions?")) return json({ sessions: [] });
      if (path.endsWith("/run")) return json(null);
      throw new Error(`unexpected URL ${path}`);
    });
    const client = new ApiClient(credential, fetcher);
    const { result } = renderHook(() => useSessions(client));
    await waitFor(() => expect(result.current.loading).toBe(false));
    act(() => result.current.setView("archived"));
    await waitFor(() => expect(result.current.sessions).toHaveLength(2));

    await act(() => result.current.createSession("project"));

    expect(result.current.view).toBe("active");
    expect(result.current.sessions).toEqual([{ ...created, archived: false }]);
    expect(result.current.selectedSessionId).toBe("session-new");
  });

  it("isolates an unseen notification session when leaving the archived view", async () => {
    const unseen = { ...sessionsPayload.sessions[0], session_id: "session-unseen" };
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url) => {
      const path = String(url);
      if (path.startsWith("/v1/tasks?")) return json({ tasks: [], next_cursor: null });
      if (path === "/v1/sessions/session-unseen") return json(unseen);
      if (path.includes("archived=true")) return json(sessionsPayload);
      if (path.startsWith("/v1/sessions?")) return json({ sessions: [] });
      if (path.endsWith("/run")) return json(null);
      throw new Error(`unexpected URL ${path}`);
    });
    const { result } = renderHook(() => useSessions(new ApiClient(credential, fetcher)));
    await waitFor(() => expect(result.current.loading).toBe(false));
    act(() => result.current.setView("archived"));
    await waitFor(() => expect(result.current.sessions).toHaveLength(2));

    act(() => result.current.selectSession("session-unseen"));
    await waitFor(() => expect(result.current.selectedSessionId).toBe("session-unseen"));

    expect(result.current.view).toBe("active");
    expect(result.current.sessions).toEqual([{ ...unseen, archived: false }]);
  });

  it("keeps the session list usable when the selected run cannot be loaded", async () => {
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url) => {
      const path = String(url);
      if (path.startsWith("/v1/tasks?")) return json({ tasks: [], next_cursor: null });
      if (path.startsWith("/v1/sessions?")) {
        return json({ sessions: [sessionsPayload.sessions[0]] });
      }
      if (path === "/v1/sessions/session-a/run") {
        return new Response(
          JSON.stringify({ error: { code: "not_found", message: "Session not found" } }),
          { status: 404 },
        );
      }
      throw new Error(`unexpected URL ${path}`);
    });
    const { result } = renderHook(() => useSessions(new ApiClient(credential, fetcher)));

    await waitFor(() => expect(result.current.mutationError).toMatch(/could not be loaded/i));

    expect(result.current.error).toBeNull();
    expect(result.current.sessions).toHaveLength(1);
    expect(result.current.selectedSessionId).toBe("session-a");
  });
  it("creates and selects the first session explicitly", async () => {
    const created = {
      session_id: "session-new",
      profile_id: "default",
      title: null,
      created_at: "2026-12-01T03:00:00Z",
      updated_at: "2026-12-01T03:00:00Z",
      workspace_id: null,
      pinned: false,
    };
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      if (String(url).startsWith("/v1/sessions?")) return json({ sessions: [] });
      if (String(url).startsWith("/v1/tasks?")) return json({ tasks: [], next_cursor: null });
      if (url === "/v1/sessions" && init?.method === "POST") return json(created);
      if (url === "/v1/sessions/session-new/run") return json(null);
      throw new Error(`unexpected URL ${String(url)}`);
    });
    const client = new ApiClient(credential, fetcher);
    const { result } = renderHook(() => useSessions(client));
    await waitFor(() => expect(result.current.loading).toBe(false));

    await act(() => result.current.createSession());

    expect(fetcher.mock.calls.map(([url, init]) => [url, init?.method])).toContainEqual([
      "/v1/sessions",
      "POST",
    ]);
    await waitFor(() =>
      expect(result.current.sessions).toEqual([{ ...created, archived: false }]),
    );
    expect(result.current.error).toBeNull();
    expect(result.current.selectedSessionId).toBe("session-new");
    expect(localStorage.getItem(SELECTED_SESSION_KEY)).toBe("session-new");
  });

  it("keeps session creation retryable after a temporary failure", async () => {
    let attempts = 0;
    const created = {
      session_id: "session-retry",
      profile_id: "default",
      title: null,
      created_at: "2026-12-01T03:00:00Z",
      updated_at: "2026-12-01T03:00:00Z",
      workspace_id: null,
      pinned: false,
    };
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      if (String(url).startsWith("/v1/sessions?")) return json({ sessions: [] });
      if (String(url).startsWith("/v1/tasks?")) return json({ tasks: [], next_cursor: null });
      if (url === "/v1/sessions" && init?.method === "POST") {
        attempts += 1;
        return attempts === 1
          ? new Response(JSON.stringify({ error: { code: "unavailable", message: "retry" } }), { status: 503 })
          : json(created);
      }
      if (url === "/v1/sessions/session-retry/run") return json(null);
      throw new Error(`unexpected URL ${String(url)}`);
    });
    const client = new ApiClient(credential, fetcher);
    const { result } = renderHook(() => useSessions(client));
    await waitFor(() => expect(result.current.loading).toBe(false));

    await act(() => result.current.createSession());
    expect(result.current.error).toBeNull();
    expect(result.current.mutationError).toMatch(/could not be created/i);

    await act(() => result.current.createSession());
    await waitFor(() => expect(result.current.selectedSessionId).toBe("session-retry"));
    expect(result.current.mutationError).toBeNull();
  });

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
