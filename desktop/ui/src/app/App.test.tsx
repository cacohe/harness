import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, beforeEach } from "vitest";

import { App } from "./App";

beforeEach(() => vi.stubGlobal("harnessDesktop", {
  openSettings: vi.fn(), reconnect: vi.fn(),
  getPanelCollapsed: vi.fn(() => false), setPanelCollapsed: vi.fn(),
}));
afterEach(() => vi.unstubAllGlobals());

describe("App", () => {
  it("does not use a leaked bootstrap grant outside the desktop shell", () => {
    vi.unstubAllGlobals();
    history.replaceState(null, "", "/desktop#bootstrap=private-grant");
    const fetcher = vi.fn<typeof fetch>();
    render(<App fetcher={fetcher} />);
    expect(screen.getByRole("heading", { name: "Harness desktop required" })).toBeVisible();
    expect(fetcher).not.toHaveBeenCalled();
  });

  it("offers reconnect when the desktop session is missing", () => {
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Reconnect" }));
    expect(window.harnessDesktop?.reconnect).toHaveBeenCalledOnce();
  });

  it("creates the first session from the authenticated empty state", async () => {
    sessionStorage.setItem(
      "harness.desktop-session",
      JSON.stringify({ token: "desktop-token", expiresAt: "2099-12-01T12:00:00Z" }),
    );
    const created = {
      session_id: "session-new",
      profile_id: "default",
      title: null,
      created_at: "2026-12-01T03:00:00Z",
      updated_at: "2026-12-01T03:00:00Z",
      workspace_id: "project",
      pinned: false,
    };
    let createdOnce = false;
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      if (String(url).startsWith("/v1/sessions?")) {
        return new Response(JSON.stringify({ sessions: createdOnce ? [created] : [] }), { status: 200 });
      }
      if (String(url).startsWith("/v1/tasks?")) {
        return new Response(JSON.stringify({ tasks: [], next_cursor: null }), { status: 200 });
      }
      if (url === "/v1/context") {
        return Response.json({ model: "test/model", workspaces: [{ workspace_id: "project", root: "/workspace/project" }] });
      }
      if (url === "/v1/sessions" && init?.method === "POST") {
        createdOnce = true;
        return new Response(JSON.stringify(created), { status: 201 });
      }
      if (url === "/v1/sessions/session-new/run") {
        return new Response(JSON.stringify(null), { status: 200 });
      }
      if (String(url).includes("/timeline")) {
        return new Response(JSON.stringify({ interactions: [], next_before_sequence: null }), { status: 200 });
      }
      throw new Error(`unexpected URL ${String(url)}`);
    });

    render(<App fetcher={fetcher} />);
    fireEvent.click(await screen.findByRole("button", { name: "+ New session" }));

    await waitFor(() => expect(screen.getByRole("button", { name: /New conversation/ })).toHaveAttribute("aria-current", "page"));
    expect(screen.getByRole("navigation", { name: "Sessions" })).toBeVisible();
  });

  it("validates a restored token and returns to recovery on 401", async () => {
    sessionStorage.setItem(
      "harness.desktop-session",
      JSON.stringify({ token: "expired-token", expiresAt: "2099-12-01T12:00:00Z" }),
    );
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({ error: { code: "unauthorized", message: "expired" } }), {
        status: 401,
      }),
    );

    render(<App fetcher={fetcher} />);

    expect(await screen.findByRole("heading", { name: "Reconnect to Harness" })).toBeVisible();
    expect(sessionStorage.length).toBe(0);
  });

  it("exchanges a desktop bootstrap only once under StrictMode", async () => {
    history.replaceState(null, "", "/desktop#bootstrap=single-use-grant");
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url) =>
      new Response(
        JSON.stringify(
          url === "/v1/desktop-sessions/exchange"
            ? { token: "desktop-token", expires_at: "2099-12-01T12:00:00Z" }
            : { sessions: [] },
        ),
        { status: 200 },
      ),
    );

    render(<StrictMode><App fetcher={fetcher} /></StrictMode>);

    expect(await screen.findByRole("heading", { name: "Harness" })).toBeVisible();
    expect(fetcher.mock.calls.filter(([url]) => url === "/v1/desktop-sessions/exchange")).toHaveLength(1);
    expect(fetcher.mock.calls.some(([url]) => String(url).includes("/v1/sessions"))).toBe(true);
  });
});
