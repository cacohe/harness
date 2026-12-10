import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { ApiClient } from "../api/client";
import type { DesktopSession } from "../api/schema";
import type { SessionController } from "../sessions/useSessions";
import { Appearance } from "../app/Appearance";
import { Workbench } from "./Workbench";

const credential: DesktopSession = { token: "token", expiresAt: "2099-01-01T00:00:00Z" };
const controllerDefaults: SessionController = {
  loading: false, error: null, sessions: [], tasks: [], selectedSessionId: null, selectedSession: null, currentRun: null,
  creating: false, mutationError: null, query: "", setQuery: vi.fn(), view: "active", setView: vi.fn(),
  sort: "recent", setSort: vi.fn(), hasMore: false, loadMore: vi.fn(),
  selectSession: vi.fn(), createSession: vi.fn(), renameSession: vi.fn(), pinSession: vi.fn(),
  archiveSession: vi.fn(), restoreSession: vi.fn(), assignProject: vi.fn(), refreshSessionTitle: vi.fn(),
};

describe("Workbench", () => {
  it("sends with Enter, keeps Shift+Enter for a newline, and ignores composing Enter", async () => {
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      if (String(url).includes("/timeline")) return Response.json({ interactions: [], next_before_sequence: null });
      if (init?.method === "POST") return Response.json({ run_id: "run", session_id: "session", submission_id: "submitted", status: "completed", terminal: true,
        journal_version: 1, journal_sequence: 1, pending_tool_call_id: null, tool_calls: [], final_text: null, final_artifacts: [], truncated: false, failure: null });
      return Response.json(null);
    });
    const sessions: SessionController = {
      ...controllerDefaults,
      loading: false, error: null, sessions: [], tasks: [], selectedSessionId: "session", currentRun: null,
      creating: false, mutationError: null, selectSession: vi.fn(), createSession: vi.fn(), refreshSessionTitle: vi.fn(),
    };
    render(<Workbench workspaces={[{ workspace_id: "project", root: "/workspace/project" }]} client={new ApiClient(credential, fetcher)} sessions={sessions} selectedSessionId="session" />);
    const composer = screen.getByLabelText("Message");
    fireEvent.change(composer, { target: { value: "Hello" } });
    fireEvent.keyDown(composer, { key: "Enter", shiftKey: true });
    expect(fetcher.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(0);
    fireEvent.keyDown(composer, { key: "Enter", isComposing: true });
    expect(fetcher.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(0);
    fireEvent.keyDown(composer, { key: "Enter" });
    await waitFor(() => expect(fetcher.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(1));
  });

  it("renders semantic panes, chronological safe text, and keyboard collapse controls", async () => {
    localStorage.setItem("harness.run-context-collapsed", "false");
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async () =>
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
      ...controllerDefaults,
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
          workspace_id: null,
          pinned: false,
        },
      ],
      tasks: [],
      selectedSessionId: "session",
      currentRun: null,
      selectSession: vi.fn(),
      createSession: vi.fn(),
      refreshSessionTitle: vi.fn(),
      creating: false,
      mutationError: null,
    };

    const { rerender } = render(<Workbench workspaces={[{ workspace_id: "project", root: "/workspace/project" }]} client={client} sessions={sessions} selectedSessionId="session" />);

    expect(await screen.findByText("<b>literal user text</b>")).toBeVisible();
    expect(document.querySelector("b")).toBeNull();
    expect(screen.getByText("assistant response")).toBeVisible();
    expect(screen.getByRole("navigation", { name: "Sessions" })).toBeVisible();
    expect(screen.getByRole("complementary", { name: "Run context" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Daily work" })).toBeVisible();
    expect(within(screen.getByRole("complementary", { name: "Run context" })).getByText("CURRENT RUN")).toBeVisible();
    const collapse = screen.getByRole("button", { name: "Collapse run context" });
    fireEvent.click(collapse);
    expect(screen.queryByRole("complementary", { name: "Run context" })).not.toBeInTheDocument();
    expect(localStorage.getItem("harness.run-context-collapsed")).toBe("true");

    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "准备发布" } });
    rerender(<Workbench workspaces={[{ workspace_id: "project", root: "/workspace/project" }]} client={client} sessions={sessions} selectedSessionId="another" />);
    expect(screen.getByLabelText("Message")).toHaveValue("");
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "Another task" } });
    rerender(<Workbench workspaces={[{ workspace_id: "project", root: "/workspace/project" }]} client={client} sessions={sessions} selectedSessionId="session" />);
    expect(screen.getByLabelText("Message")).toHaveValue("准备发布");
    await screen.findByText("assistant response");
  });

  it("keeps archived conversation details read-only", async () => {
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url) =>
      String(url).includes("/timeline")
        ? Response.json({ interactions: [], next_before_sequence: null })
        : Response.json(null));
    const archived = {
      session_id: "archived-session",
      profile_id: "default",
      title: "Archived work",
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T01:00:00Z",
      archived: true,
      workspace_id: "project",
      pinned: false,
    };
    const sessions: SessionController = {
      ...controllerDefaults,
      view: "archived",
      sessions: [archived],
      selectedSessionId: archived.session_id,
      selectedSession: archived,
    };

    render(<Workbench workspaces={[{ workspace_id: "project", root: "/workspace/project" }]} client={new ApiClient(credential, fetcher)} sessions={sessions} selectedSessionId={archived.session_id} />);

    expect(screen.getByRole("button", { name: "Activity" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Rename conversation" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Changes" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Message")).toBeDisabled();
  });

  it("starts with details closed and restores focus to its toggle after Escape", async () => {
    const fetcher = vi.fn<typeof fetch>(async (url) =>
      String(url).includes("/timeline")
        ? Response.json({ interactions: [], next_before_sequence: null })
        : Response.json(null));
    const sessions: SessionController = {
      ...controllerDefaults,
      loading: false, error: null, sessions: [], tasks: [], selectedSessionId: "session", currentRun: null,
      creating: false, mutationError: null, selectSession: vi.fn(), createSession: vi.fn(), refreshSessionTitle: vi.fn(),
    };
    vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
    render(<Workbench workspaces={[{ workspace_id: "project", root: "/workspace/project" }]} client={new ApiClient(credential, fetcher)} sessions={sessions} selectedSessionId="session" />);
    expect(screen.queryByRole("navigation", { name: "Sessions" })).not.toBeInTheDocument();
    expect(screen.queryByRole("complementary", { name: "Run context" })).not.toBeInTheDocument();
    const toggle = screen.getByRole("button", { name: "Show run context" });
    fireEvent.click(toggle);
    expect(screen.getByRole("complementary", { name: "Run context" })).toBeVisible();
    const dialog = document.createElement("dialog");
    document.body.append(dialog);
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.getByRole("complementary", { name: "Run context" })).toBeVisible();
    dialog.remove();
    screen.getByRole("complementary", { name: "Run context" }).focus();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("complementary", { name: "Run context" })).not.toBeInTheDocument();
    expect(toggle).toHaveFocus();
    const sessionsToggle = screen.getByRole("button", { name: "Show sessions" });
    fireEvent.click(sessionsToggle);
    expect(screen.getByRole("navigation", { name: "Sessions" })).toBeVisible();
    const newSession = screen.getByRole("button", { name: /New session/ });
    expect(newSession).toHaveFocus();
    const lastControl = within(screen.getByRole("region", { name: "project" })).getByRole("button");
    lastControl.focus();
    expect(fireEvent.keyDown(lastControl, { key: "Tab" })).toBe(false);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("navigation", { name: "Sessions" })).not.toBeInTheDocument();
    expect(sessionsToggle).toHaveFocus();
    vi.unstubAllGlobals();
  });

  it("keeps drawer keyboard controls working when Appearance is open elsewhere", () => {
    const fetcher = vi.fn<typeof fetch>(async (url) =>
      String(url).includes("/timeline")
        ? Response.json({ interactions: [], next_before_sequence: null })
        : Response.json(null));
    const sessions: SessionController = {
      ...controllerDefaults,
      loading: false, error: null, sessions: [], tasks: [], selectedSessionId: "session", currentRun: null,
      creating: false, mutationError: null, selectSession: vi.fn(), createSession: vi.fn(), refreshSessionTitle: vi.fn(),
    };
    vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
    try {
      render(<><Appearance /><Workbench workspaces={[{ workspace_id: "project", root: "/workspace/project" }]} client={new ApiClient(credential, fetcher)} sessions={sessions} selectedSessionId="session" /></>);
      fireEvent.click(screen.getByText("Appearance", { selector: "summary" }));
      expect(document.querySelector(".appearance[open]")).toBeInTheDocument();

      const sessionsToggle = screen.getByRole("button", { name: "Show sessions" });
      fireEvent.click(sessionsToggle);
      const newSession = screen.getByRole("button", { name: /New session/ });
      expect(newSession).toHaveFocus();
      const lastControl = within(screen.getByRole("region", { name: "project" })).getByRole("button");
      lastControl.focus();
      expect(fireEvent.keyDown(lastControl, { key: "Tab" })).toBe(false);
      fireEvent.keyDown(newSession, { key: "Escape" });
      expect(screen.queryByRole("navigation", { name: "Sessions" })).not.toBeInTheDocument();
      expect(sessionsToggle).toHaveFocus();

      const contextToggle = screen.getByRole("button", { name: "Show run context" });
      fireEvent.click(contextToggle);
      const context = screen.getByRole("complementary", { name: "Run context" });
      expect(context).toHaveFocus();
      expect(fireEvent.keyDown(context, { key: "Tab" })).toBe(false);
      fireEvent.keyDown(context, { key: "Escape" });
      expect(screen.queryByRole("complementary", { name: "Run context" })).not.toBeInTheDocument();
      expect(contextToggle).toHaveFocus();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("keeps the bounded approval preview and controls in a conversation with collapsed context", async () => {
    localStorage.setItem("harness.run-context-collapsed", "true");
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
      ...controllerDefaults,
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
      refreshSessionTitle: vi.fn(),
      creating: false,
      mutationError: null,
    };

    render(<Workbench workspaces={[{ workspace_id: "project", root: "/workspace/project" }]} client={new ApiClient(credential, fetcher)} sessions={sessions} selectedSessionId="session" />);

    expect(screen.queryByRole("complementary", { name: "Run context" })).toBeNull();
    expect(within(screen.getByRole("banner")).getByText("Approval required")).toBeVisible();
    const conversation = within(screen.getByRole("region", { name: "Conversation" }));
    expect(await conversation.findByText("notes.txt")).toBeVisible();
    expect(conversation.getByRole("button", { name: "Approve" })).toBeVisible();
    expect(conversation.getByRole("button", { name: "Deny" })).toBeVisible();
  });

  it("clears only confirmed drafts and keeps newer edits while a submission is pending", async () => {
    let reply: ((value: Response) => void) | undefined;
    let lastRun: SessionController["currentRun"] = null;
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      if (String(url).includes("/timeline")) {
        return Response.json({ interactions: [], next_before_sequence: null });
      }
      if (init?.method === "POST") {
        const { submission_id } = JSON.parse(String(init.body));
        lastRun = {
          run_id: "run", session_id: "session", submission_id, status: "completed",
          terminal: true, journal_version: 1, journal_sequence: 1, pending_tool_call_id: null,
          tool_calls: [], final_text: "Done", final_artifacts: [], truncated: false, failure: null,
        };
        return await new Promise<Response>((resolve) => { reply = resolve; });
      }
      return Response.json(lastRun);
    });
    const sessions: SessionController = {
      ...controllerDefaults,
      loading: false, error: null, sessions: [], tasks: [], selectedSessionId: "session",
      currentRun: null, creating: false, mutationError: null, selectSession: vi.fn(),
      createSession: vi.fn(), refreshSessionTitle: vi.fn(),
    };
    render(<Workbench workspaces={[{ workspace_id: "project", root: "/workspace/project" }]} client={new ApiClient(credential, fetcher)} sessions={sessions} selectedSessionId="session" />);
    expect(await screen.findByText("What would you like to work on?")).toBeVisible();
    const composer = screen.getByLabelText("Message");
    const send = screen.getByRole("button", { name: "Send" });
    fireEvent.change(composer, { target: { value: "First request" } });
    fireEvent.click(send);
    expect(composer).toHaveValue("First request");
    fireEvent.change(composer, { target: { value: "Follow-up" } });
    reply?.(Response.json(lastRun));
    await waitFor(() => expect(send).toBeEnabled());
    expect(composer).toHaveValue("Follow-up");

    fireEvent.click(send);
    lastRun = null;
    reply?.(Response.json({ error: { code: "unavailable", message: "Busy" } }, { status: 503 }));
    expect(await screen.findByText(/send could not be confirmed/i)).toBeVisible();
    expect(composer).toHaveValue("Follow-up");

    fireEvent.click(send);
    reply?.(Response.json(lastRun));
    await waitFor(() => expect(composer).toHaveValue(""));
    expect(sessions.refreshSessionTitle).toHaveBeenCalledTimes(2);
  });

  it("keeps a draft edited away and back to the submitted text", async () => {
    let reply: ((response: Response) => void) | undefined;
    let run: SessionController["currentRun"] = null;
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      if (String(url).includes("/timeline")) {
        return Response.json({ interactions: [], next_before_sequence: null });
      }
      if (init?.method === "POST") {
        const { submission_id } = JSON.parse(String(init.body));
        run = {
          run_id: "run", session_id: "session", submission_id, status: "completed",
          terminal: true, journal_version: 1, journal_sequence: 1, pending_tool_call_id: null,
          tool_calls: [], final_text: "Done", final_artifacts: [], truncated: false, failure: null,
        };
        return new Promise<Response>((resolve) => { reply = resolve; });
      }
      return Response.json(run);
    });
    const sessions: SessionController = {
      ...controllerDefaults,
      loading: false, error: null, sessions: [], tasks: [], selectedSessionId: "session",
      currentRun: null, creating: false, mutationError: null, selectSession: vi.fn(),
      createSession: vi.fn(), refreshSessionTitle: vi.fn(),
    };
    render(<Workbench workspaces={[{ workspace_id: "project", root: "/workspace/project" }]} client={new ApiClient(credential, fetcher)} sessions={sessions} selectedSessionId="session" />);
    const composer = screen.getByLabelText("Message");
    fireEvent.change(composer, { target: { value: "foo" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    fireEvent.change(composer, { target: { value: "bar" } });
    fireEvent.change(composer, { target: { value: "foo" } });
    reply?.(Response.json(run));
    await waitFor(() => expect(screen.getByRole("button", { name: "Send" })).toBeEnabled());
    expect(composer).toHaveValue("foo");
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
      ...controllerDefaults,
      loading: false,
      error: null,
      mutationError: null,
      sessions: [],
      tasks: [],
      selectedSessionId: "session",
      currentRun: null,
      selectSession: vi.fn(),
      createSession: vi.fn(),
      refreshSessionTitle: vi.fn(),
      creating: false,
    };
    render(<Workbench workspaces={[{ workspace_id: "project", root: "/workspace/project" }]} client={new ApiClient(credential, fetcher)} sessions={sessions} selectedSessionId="session" />);

    fireEvent.click(await screen.findByRole("button", { name: "Retry history" }));

    expect(await screen.findByText("restored history")).toBeVisible();
  });
});
