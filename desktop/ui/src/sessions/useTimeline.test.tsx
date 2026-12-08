import { act, renderHook, waitFor } from "@testing-library/react";

import { ApiClient } from "../api/client";
import type { DesktopSession } from "../api/schema";
import { useTimeline } from "./useTimeline";

const credential: DesktopSession = { token: "token", expiresAt: "2099-01-01T00:00:00Z" };

function page(interactions: unknown[], next: number | null): Response {
  return new Response(
    JSON.stringify({ interactions, next_before_sequence: next }),
    { status: 200 },
  );
}

function message(sequence: number, text: string) {
  return {
    sequence_from: sequence,
    sequence_through: sequence,
    kind: sequence % 2 ? "user_message" : "assistant_message",
    text,
  };
}

describe("useTimeline", () => {
  it("renders the newest server page chronologically and prepends older pages without overlap", async () => {
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url) => {
      if (String(url).includes("before=3")) return page([message(2, "two"), message(1, "one")], null);
      return page([message(4, "four"), message(3, "three")], 3);
    });
    const client = new ApiClient(credential, fetcher);
    const { result } = renderHook(() => useTimeline(client, "session"));

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.interactions.map((item) => item.sequence_from)).toEqual([3, 4]);

    await act(() => result.current.loadOlder());

    expect(result.current.interactions.map((item) => item.sequence_from)).toEqual([1, 2, 3, 4]);
    expect(result.current.hasOlder).toBe(false);
  });

  it("aborts the prior page request when the selected session changes", async () => {
    let firstSignal: AbortSignal | null = null;
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      if (String(url).includes("session-a")) {
        firstSignal = init?.signal ?? null;
        return await new Promise<Response>(() => undefined);
      }
      return page([], null);
    });
    const client = new ApiClient(credential, fetcher);
    const { result, rerender } = renderHook(
      ({ sessionId }) => useTimeline(client, sessionId),
      { initialProps: { sessionId: "session-a" } },
    );
    await waitFor(() => expect(firstSignal).not.toBeNull());

    rerender({ sessionId: "session-b" });

    await waitFor(() => expect(firstSignal?.aborted).toBe(true));
    await waitFor(() => expect(result.current.loading).toBe(false));
  });

  it("reloads the newest page after a committed run changes the conversation", async () => {
    let version = 1;
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async () =>
      page([message(version, `message-${version}`)], null),
    );
    const client = new ApiClient(credential, fetcher);
    const { result } = renderHook(() => useTimeline(client, "session"));
    await waitFor(() => expect(result.current.loading).toBe(false));

    version = 2;
    await act(() => result.current.refresh());

    expect(result.current.interactions.map((item) => item.text)).toEqual(["message-2"]);
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it("retains visible history when a refresh temporarily fails", async () => {
    let requests = 0;
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async () => {
      requests += 1;
      if (requests === 1) return page([message(1, "visible")], null);
      return new Response(
        JSON.stringify({ error: { code: "unavailable", message: "retry" } }),
        { status: 503 },
      );
    });
    const client = new ApiClient(credential, fetcher);
    const { result } = renderHook(() => useTimeline(client, "session"));
    await waitFor(() => expect(result.current.loading).toBe(false));

    await act(() => result.current.refresh());

    expect(result.current.interactions.map((item) => item.text)).toEqual(["visible"]);
    expect(result.current.error).toMatch(/refresh/i);
  });

  it("aborts a manual refresh when the workbench unmounts", async () => {
    let requests = 0;
    const refresh: { signal?: AbortSignal } = {};
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (_url, init) => {
      requests += 1;
      if (requests === 1) return page([], null);
      if (init?.signal) refresh.signal = init.signal;
      return await new Promise<Response>(() => undefined);
    });
    const client = new ApiClient(credential, fetcher);
    const { result, unmount } = renderHook(() => useTimeline(client, "session"));
    await waitFor(() => expect(result.current.loading).toBe(false));

    act(() => { void result.current.refresh(); });
    await waitFor(() => expect(refresh.signal).toBeDefined());
    unmount();

    expect(refresh.signal?.aborted).toBe(true);
  });
});
