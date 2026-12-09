import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ApiClient } from "../api/client";
import { ProjectChangesPane } from "./ProjectChangesPane";

it("shows bounded project status and a text diff", async () => {
  const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url) => {
    if (String(url).includes("/diff?")) return Response.json({ path: "src/main.py", diff: "-before\n+after", truncated: false });
    return Response.json({ files: [{ path: "src/main.py", status: " M", staged: false, untracked: false }], truncated: false });
  });
  render(<ProjectChangesPane client={new ApiClient({ token: "token", expiresAt: "2099-01-01T00:00:00Z" }, fetcher)} sessionId="session" />);
  fireEvent.click(await screen.findByRole("button", { name: /src\/main.py/ }));
  expect(await screen.findByText((_, node) => node?.tagName === "PRE" && node.textContent === "-before\n+after")).toBeVisible();
  await waitFor(() => expect(fetcher.mock.calls.some(([url]) => String(url).includes("/diff?"))).toBe(true));
});
