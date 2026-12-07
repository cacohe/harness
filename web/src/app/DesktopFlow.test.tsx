import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { App } from "./App";

afterEach(() => vi.unstubAllGlobals());

it("shows the live model and authorized directory and opens desktop settings", async () => {
  history.replaceState(null, "", "/?desktop=1");
  sessionStorage.setItem("harness.browser-session", JSON.stringify({
    token: "test-token", expiresAt: "2099-12-01T12:00:00Z",
  }));
  const openSettings = vi.fn();
  vi.stubGlobal("harnessDesktop", { openSettings });
  const fetcher = vi.fn<typeof fetch>(async (url) => Response.json(
    url === "/v1/context"
      ? { model: "openai/test", workspaces: [{ workspace_id: "project", root: "/src/project" }] }
      : String(url).includes("/tasks") ? { tasks: [], next_cursor: null } : { sessions: [] },
  ));
  render(<App fetcher={fetcher} />);
  expect(await screen.findByText("openai/test")).toBeVisible();
  expect(screen.getByText("/src/project")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Model and project settings" }));
  expect(openSettings).toHaveBeenCalledOnce();
});

it("reconnects a signed-out desktop window from its recovery screen", () => {
  history.replaceState(null, "", "/?desktop=1");
  const reconnect = vi.fn();
  vi.stubGlobal("harnessDesktop", { reconnect });
  render(<App />);
  fireEvent.click(screen.getByRole("button", { name: "Reconnect" }));
  expect(reconnect).toHaveBeenCalledOnce();
});

it("offers reconnect when the service revokes an already open desktop session", async () => {
  history.replaceState(null, "", "/?desktop=1");
  vi.stubGlobal("harnessDesktop", { reconnect: vi.fn() });
  sessionStorage.setItem("harness.browser-session", JSON.stringify({
    token: "revoked-after-validation", expiresAt: "2099-12-01T12:00:00Z",
  }));
  const fetcher = vi.fn<typeof fetch>(async (url) =>
    url === "/v1/sessions?limit=1"
      ? Response.json({ sessions: [] })
      : Response.json({ error: { code: "unauthorized", message: "Unauthorized" } }, { status: 401 }),
  );
  render(<App fetcher={fetcher} />);
  expect(await screen.findByRole("button", { name: "Reconnect" })).toBeVisible();
});
