import { fireEvent, render, screen } from "@testing-library/react";

import { ApiClient } from "../api/client";
import type { BrowserSession } from "../api/schema";
import type { SessionController } from "../sessions/useSessions";
import { Workbench } from "./Workbench";

const credential: BrowserSession = { token: "token", expiresAt: "2099-01-01T00:00:00Z" };

describe("Workbench", () => {
  it("renders semantic panes, chronological safe text, and keyboard collapse controls", async () => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({
          interactions: [
            {
              sequence_from: 2,
              sequence_through: 2,
              kind: "assistant_message",
              text: "assistant response",
            },
            {
              sequence_from: 1,
              sequence_through: 1,
              kind: "user_message",
              text: "<b>literal user text</b>",
            },
          ],
          next_before_sequence: null,
        }),
        { status: 200 },
      ),
    );
    const client = new ApiClient(credential, fetcher);
    const sessions: SessionController = {
      loading: false,
      error: null,
      sessions: [
        {
          session_id: "session",
          profile_id: "default",
          title: "Daily work",
          created_at: "2026-12-01T00:00:00Z",
          updated_at: "2026-12-01T01:00:00Z",
          archived: false,
        },
      ],
      tasks: [],
      selectedSessionId: "session",
      currentRun: null,
      selectSession: vi.fn(),
    };

    render(<Workbench client={client} sessions={sessions} selectedSessionId="session" />);

    expect(await screen.findByText("<b>literal user text</b>")).toBeVisible();
    expect(document.querySelector("b")).toBeNull();
    expect(screen.getByText("assistant response")).toBeVisible();
    expect(screen.getByRole("navigation", { name: "Sessions" })).toBeVisible();
    expect(screen.getByRole("complementary", { name: "Run context" })).toBeVisible();
    const collapse = screen.getByRole("button", { name: "Collapse run context" });
    fireEvent.click(collapse);
    expect(screen.queryByRole("complementary", { name: "Run context" })).not.toBeInTheDocument();
    expect(localStorage.getItem("harness.run-context-collapsed")).toBe("true");
  });
});
