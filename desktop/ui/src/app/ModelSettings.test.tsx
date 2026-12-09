import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import type { RunView } from "../api/types";
import { ApiClient } from "../api/client";
import { RunFeedback } from "../workbench/RunFeedback";
import { ModelSettings } from "./ModelSettings";

it("tests the draft without saving, then clears the key on save", async () => {
  const stored = { model: "openai/project", api_base: "", credential: "No saved key", source: "Project configuration", needs_key: true };
  const writes: string[] = [];
  const fetcher = vi.fn<typeof fetch>(async (url, init) => {
    if (init?.method === "GET") return Response.json(stored);
    writes.push(String(init?.method));
    expect(JSON.parse(String(init?.body)).api_key).toBe("test-secret");
    if (String(url).endsWith("/test")) {
      return Response.json({ error: { code: "model_auth_failed", message: "Check the API key." } }, { status: 422 });
    }
    stored.needs_key = false;
    return new Response(null, { status: 204 });
  });
  const client = new ApiClient({ token: "token", expiresAt: "2099-01-01T00:00:00Z" }, fetcher);
  // jsdom has no native dialog presentation.
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", { configurable: true, value() { this.open = true; } });
  render(<ModelSettings client={client} />);
  fireEvent.click(await screen.findByRole("button", { name: "Configure model API key" }));
  const key = screen.getByLabelText("API key");
  fireEvent.change(key, { target: { value: "test-secret" } });
  fireEvent.click(screen.getByRole("button", { name: "Test connection" }));
  expect(await screen.findByText("Check the API key.")).toBeVisible();
  expect(writes).toEqual(["POST"]);
  fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
  await waitFor(() => expect(key).toHaveValue(""));
  expect(await screen.findByText("Settings saved for the next run.")).toBeVisible();
  expect(writes).toEqual(["POST", "PUT"]);
});

it("tests and saves DeepSeek from the failed-run recovery entry", async () => {
  const stored = { model: "deepseek/deepseek-chat", api_base: "https://api.deepseek.com/v1", credential: "Saved key", source: "Project configuration", needs_key: false };
  const writes: Array<{ method: string; url: string; body: Record<string, unknown> }> = [];
  const fetcher = vi.fn<typeof fetch>(async (url, init) => {
    if (init?.method === "GET") return Response.json(stored);
    writes.push({ method: String(init?.method), url: String(url), body: JSON.parse(String(init?.body)) });
    return new Response(null, { status: 204 });
  });
  const client = new ApiClient({ token: "token", expiresAt: "2099-01-01T00:00:00Z" }, fetcher);
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", { configurable: true, value() { this.open = true; } });

  const run: RunView = {
    run_id: "run", session_id: "session", submission_id: "submission", status: "failed", terminal: true,
    journal_version: 1, journal_sequence: 1, pending_tool_call_id: null, tool_calls: [], final_text: null,
    final_artifacts: [], truncated: false, failure: { code: "model_failed", message: "unsafe" },
  };
  function RecoverySettings() {
    const [openRequest, setOpenRequest] = useState(0);
    return <>
      <RunFeedback currentRun={{ run, busy: false, decide: vi.fn() }} onOpenModelSettings={() => setOpenRequest(value => value + 1)} />
      <ModelSettings client={client} openRequest={openRequest} />
    </>;
  }

  render(<RecoverySettings />);
  await screen.findByRole("button", { name: "Model settings" });
  fireEvent.click(screen.getByRole("button", { name: "Open model settings" }));

  expect(await screen.findByRole("dialog")).toHaveAttribute("open");
  expect(screen.getByLabelText("Model")).toHaveValue("deepseek/deepseek-chat");
  fireEvent.change(screen.getByLabelText("API key"), { target: { value: "deepseek-secret" } });
  fireEvent.click(screen.getByRole("button", { name: "Test connection" }));
  expect(await screen.findByText("Connection successful. The model replied.")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
  expect(await screen.findByText("Settings saved for the next run.")).toBeVisible();
  expect(writes.map(({ method, url }) => [method, url])).toEqual([
    ["POST", "/v1/model-settings/test"],
    ["PUT", "/v1/model-settings"],
  ]);
  expect(writes[0].body).toMatchObject({
    model: "deepseek/deepseek-chat", api_base: "https://api.deepseek.com/v1", api_key: "deepseek-secret",
  });
  expect(writes[1].body).toEqual(writes[0].body);
});
