import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { StrictMode } from "react";

import { App } from "./App";

describe("App", () => {
  it("directs an unauthenticated tab back to harness web", () => {
    render(<App />);
    expect(screen.getByRole("heading", { name: "Open Harness from the CLI" })).toBeVisible();
    expect(screen.getByText(/harness web/)).toBeVisible();
  });

  it("restores a valid tab session and signs out locally even if revoke fails", async () => {
    sessionStorage.setItem(
      "harness.browser-session",
      JSON.stringify({ token: "browser-token", expiresAt: "2099-12-01T12:00:00Z" }),
    );
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (_url, init) => {
      if (init?.method === "DELETE") throw new TypeError("offline");
      if (String(_url).startsWith("/v1/tasks?")) {
        return new Response(JSON.stringify({ tasks: [], next_cursor: null }), { status: 200 });
      }
      return new Response(JSON.stringify({ sessions: [] }), { status: 200 });
    });

    render(<App fetcher={fetcher} />);
    expect(await screen.findByRole("heading", { name: "Harness is ready" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Sign out this tab" }));

    await waitFor(() => expect(sessionStorage.length).toBe(0));
    expect(screen.getByText(/server-side expiry remains authoritative/)).toBeVisible();
  });

  it("validates a restored token and returns to recovery on 401", async () => {
    sessionStorage.setItem(
      "harness.browser-session",
      JSON.stringify({ token: "expired-token", expiresAt: "2099-12-01T12:00:00Z" }),
    );
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({ error: { code: "unauthorized", message: "expired" } }), {
        status: 401,
      }),
    );

    render(<App fetcher={fetcher} />);

    expect(await screen.findByRole("heading", { name: "Open Harness from the CLI" })).toBeVisible();
    expect(sessionStorage.length).toBe(0);
  });

  it("exchanges a bootstrap only once under StrictMode", async () => {
    history.replaceState(null, "", "/#bootstrap=single-use-grant");
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url) =>
      new Response(
        JSON.stringify(
          url === "/v1/browser-sessions/exchange"
            ? { token: "browser-token", expires_at: "2099-12-01T12:00:00Z" }
            : { sessions: [] },
        ),
        { status: 200 },
      ),
    );

    render(<StrictMode><App fetcher={fetcher} /></StrictMode>);

    expect(await screen.findByRole("heading", { name: "Harness is ready" })).toBeVisible();
    expect(
      fetcher.mock.calls.filter(([url]) => url === "/v1/browser-sessions/exchange"),
    ).toHaveLength(1);
    expect(fetcher.mock.calls.some(([url]) => String(url).includes("/v1/sessions"))).toBe(true);
  });
});
