import { fireEvent, render, screen, waitFor } from "@testing-library/react";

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
    const fetcher = vi.fn<typeof fetch>().mockRejectedValue(new TypeError("offline"));

    render(<App fetcher={fetcher} />);
    expect(screen.getByRole("heading", { name: "Harness is ready" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Sign out this tab" }));

    await waitFor(() => expect(sessionStorage.length).toBe(0));
    expect(screen.getByText(/server-side expiry remains authoritative/)).toBeVisible();
  });
});
