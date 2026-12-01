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
      createSession: vi.fn(),
      creating: false,
      mutationError: null,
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

  it("exposes approval controls with the bounded server preview", async () => {
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url) => {
      if (String(url).includes("/timeline")) {
        return new Response(JSON.stringify({ interactions: [], next_before_sequence: null }), { status: 200 });
      }
      if (String(url).includes("/run")) {
        return new Response(JSON.stringify(null), { status: 200 });
      }
      throw new Error(`unexpected URL ${String(url)}`);
    });
    const sessions: SessionController = {
      loading: false,
      error: null,
      sessions: [],
      tasks: [],
      selectedSessionId: "session",
      currentRun: {
        run_id: "run",
        session_id: "session",
        submission_id: "submission",
        status: "waiting_approval",
        terminal: false,
        journal_version: 1,
        journal_sequence: 1,
        pending_tool_call_id: "call",
        tool_calls: [{
          tool_call_id: "call",
          name: "apply_patch",
          approval_scope: "workspace",
          workspace_id: "project",
          approval_preview: { operation: "write", resource: "notes.txt" },
          requires_approval: true,
          approved: null,
          settled: false,
        }],
        final_text: null,
        final_artifacts: [],
        truncated: false,
        failure: null,
      },
      selectSession: vi.fn(),
      createSession: vi.fn(),
      creating: false,
      mutationError: null,
    };

    render(<Workbench client={new ApiClient(credential, fetcher)} sessions={sessions} selectedSessionId="session" />);

    expect(await screen.findByText("notes.txt")).toBeVisible();
    expect(screen.getByRole("button", { name: "Approve" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Deny" })).toBeVisible();
  });

  it("lets the user retry a failed conversation load", async () => {
    let attempts = 0;
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url) => {
      if (String(url).includes("/timeline")) {
        attempts += 1;
        return attempts === 1
          ? new Response(JSON.stringify({ error: { code: "unavailable", message: "retry" } }), { status: 503 })
          : new Response(JSON.stringify({
              interactions: [{
                sequence_from: 1,
                sequence_through: 1,
                kind: "user_message",
                text: "restored history",
              }],
              next_before_sequence: null,
            }), { status: 200 });
      }
      throw new Error(`unexpected URL ${String(url)}`);
    });
    const sessions: SessionController = {
      loading: false,
      error: null,
      mutationError: null,
      sessions: [],
      tasks: [],
      selectedSessionId: "session",
      currentRun: null,
      selectSession: vi.fn(),
      createSession: vi.fn(),
      creating: false,
    };
    render(<Workbench client={new ApiClient(credential, fetcher)} sessions={sessions} selectedSessionId="session" />);

    fireEvent.click(await screen.findByRole("button", { name: "Retry history" }));

    expect(await screen.findByText("restored history")).toBeVisible();
  });
});
