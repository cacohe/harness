import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ApiClient } from "../api/client";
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

it("opens from a failed run without invoking native settings", async () => {
  const stored = { model: "deepseek/deepseek-chat", api_base: "https://api.deepseek.com/v1", credential: "Saved key", source: "Project configuration", needs_key: false };
  const fetcher = vi.fn<typeof fetch>(async () => Response.json(stored));
  const client = new ApiClient({ token: "token", expiresAt: "2099-01-01T00:00:00Z" }, fetcher);
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", { configurable: true, value() { this.open = true; } });

  const { rerender } = render(<ModelSettings client={client} openRequest={0} />);
  await screen.findByRole("button", { name: "Model settings" });
  rerender(<ModelSettings client={client} openRequest={1} />);

  expect(await screen.findByRole("dialog")).toHaveAttribute("open");
  expect(screen.getByLabelText("Model")).toHaveValue("deepseek/deepseek-chat");
});
