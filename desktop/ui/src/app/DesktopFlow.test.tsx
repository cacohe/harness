import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { App } from "./App";

beforeEach(() => vi.stubGlobal("harnessDesktop", { openSettings: vi.fn(), reconnect: vi.fn() }));
afterEach(() => vi.unstubAllGlobals());

it("shows the live model and authorized directory and opens projects in place", async () => {
  history.replaceState(null, "", "/desktop");
  sessionStorage.setItem("harness.desktop-session", JSON.stringify({
    token: "test-token", expiresAt: "2099-12-01T12:00:00Z",
  }));
  const openSettings = vi.fn();
  vi.stubGlobal("harnessDesktop", { openSettings });
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", {
    configurable: true, value() { this.open = true; },
  });
  const fetcher = vi.fn<typeof fetch>(async (url) => Response.json(
    url === "/v1/context"
      ? { model: "openai/test", workspaces: [{ workspace_id: "project", root: "/src/project" }] }
      : String(url).includes("/tasks") ? { tasks: [], next_cursor: null } : { sessions: [] },
  ));
  render(<App fetcher={fetcher} />);
  expect(await screen.findByText("openai/test")).toBeVisible();
  expect(screen.getByText("/src/project")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Projects" }));
  expect(screen.getByRole("dialog", { name: "Projects" })).toBeVisible();
  expect(openSettings).not.toHaveBeenCalled();
});

it("opens the shared model settings from the desktop workbench", async () => {
  history.replaceState(null, "", "/");
  sessionStorage.setItem("harness.desktop-session", JSON.stringify({
    token: "test-token", expiresAt: "2099-12-01T12:00:00Z",
  }));
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", {
    configurable: true, value() { this.open = true; },
  });
  const fetcher = vi.fn<typeof fetch>(async (url) => {
    if (url === "/v1/model-settings") return Response.json({
      model: "openai/shared", api_base: "", source: "Configuration file",
      credential: "Environment", needs_key: false, revision: "revision-1",
    });
    if (String(url).includes("/tasks")) return Response.json({ tasks: [], next_cursor: null });
    return Response.json({ sessions: [] });
  });
  render(<App fetcher={fetcher} />);
  const button = await screen.findByRole("button", { name: "Model settings" });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  expect(await screen.findByText("Current configuration: Configuration file · Environment")).toBeVisible();
});

it.each([false, true])("refreshes the execution context after saving a different model (active session: %s)", async (activeSession) => {
  vi.stubGlobal("harnessDesktop", { openSettings: vi.fn(), reconnect: vi.fn(), getPanelCollapsed: vi.fn(() => false), setPanelCollapsed: vi.fn() });
  history.replaceState(null, "", "/desktop");
  sessionStorage.setItem("harness.desktop-session", JSON.stringify({
    token: "test-token", expiresAt: "2099-12-01T12:00:00Z",
  }));
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", {
    configurable: true, value() { this.open = true; },
  });
  let activeModel = "openai/old";
  const sessions = activeSession ? [{
    session_id: "session", profile_id: "default", title: "Conversation",
    created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z", workspace_id: null, pinned: false,
  }] : [];
  const fetcher = vi.fn<typeof fetch>(async (url, init) => {
    if (url === "/v1/context") {
      return Response.json({ model: activeModel, workspaces: [] });
    }
    if (url === "/v1/model-settings" && init?.method === "GET") {
      return Response.json({ model: activeModel, api_base: "", source: "Desktop settings", credential: "Environment", needs_key: false });
    }
    if (url === "/v1/model-settings" && init?.method === "PUT") {
      activeModel = JSON.parse(String(init.body)).model;
      return new Response(null, { status: 204 });
    }
    if (String(url).includes("/tasks")) return Response.json({ tasks: [], next_cursor: null });
    if (String(url).includes("/timeline")) return Response.json({ interactions: [], next_before_sequence: null });
    if (url === "/v1/sessions/session/run") return Response.json(null);
    if (String(url).startsWith("/v1/sessions?")) return Response.json({ sessions });
    throw new Error(`unexpected URL ${String(url)}`);
  });

  render(<App fetcher={fetcher} />);
  expect(await within(await screen.findByLabelText("Execution context")).findByText("openai/old")).toBeVisible();
  if (activeSession) await screen.findByRole("navigation", { name: "Sessions" });
  fireEvent.click(await within(screen.getAllByRole("banner")[0]).findByRole("button", { name: "Model settings" }));
  fireEvent.change(screen.getByLabelText("Model"), { target: { value: "anthropic/new" } });
  fireEvent.click(screen.getByRole("button", { name: "Save settings" }));

  expect(await screen.findByText("Settings saved for the next run.")).toBeVisible();
  expect(await within(screen.getByLabelText("Execution context")).findByText("anthropic/new")).toBeVisible();
  await waitFor(() => expect(fetcher.mock.calls.filter(([url]) => url === "/v1/context")).toHaveLength(2));
});

it("reconnects a signed-out desktop window from its recovery screen", () => {
  history.replaceState(null, "", "/desktop");
  const reconnect = vi.fn();
  vi.stubGlobal("harnessDesktop", { reconnect });
  render(<App />);
  fireEvent.click(screen.getByRole("button", { name: "Reconnect" }));
  expect(reconnect).toHaveBeenCalledOnce();
});

it("offers reconnect when the service revokes an already open desktop session", async () => {
  history.replaceState(null, "", "/desktop");
  vi.stubGlobal("harnessDesktop", { reconnect: vi.fn() });
  sessionStorage.setItem("harness.desktop-session", JSON.stringify({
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
