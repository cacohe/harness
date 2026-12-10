import { fireEvent, render, screen, within } from "@testing-library/react";

import type { SessionController } from "../sessions/useSessions";
import { SessionPane } from "./SessionPane";

function controller(): SessionController {
  return {
    loading: false, error: null, tasks: [], selectedSessionId: "one", selectedSession: null, currentRun: null,
    creating: false, mutationError: null, query: "", setQuery: vi.fn(), view: "active", setView: vi.fn(),
    sort: "recent", setSort: vi.fn(), hasMore: false, loadMore: vi.fn(), selectSession: vi.fn(),
    createSession: vi.fn(), renameSession: vi.fn(), pinSession: vi.fn(), archiveSession: vi.fn(),
    restoreSession: vi.fn(), assignProject: vi.fn(), refreshSessionTitle: vi.fn(),
    sessions: [
      { session_id: "one", profile_id: "default", title: "Fix parser", created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-02T00:00:00Z", workspace_id: "project", pinned: true, archived: false },
      { session_id: "two", profile_id: "default", title: "Older task", created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z", workspace_id: null, pinned: false, archived: false },
      { session_id: "three", profile_id: "default", title: "Missing root", created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z", workspace_id: "removed", pinned: false, archived: false },
    ],
  };
}

it("groups projects and exposes management actions", () => {
  const sessions = controller();
  render(<SessionPane sessions={sessions} workspaces={[{ workspace_id: "project", root: "/code/harness" }]} />);
  expect(within(screen.getByRole("region", { name: "harness" })).getByText("Fix parser")).toBeVisible();
  expect(within(screen.getByRole("region", { name: "Unassigned" })).getByText("Older task")).toBeVisible();
  expect(within(screen.getByRole("region", { name: "Unavailable projects" })).getByText("Missing root")).toBeVisible();
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "parser" } });
  expect(sessions.setQuery).toHaveBeenCalledWith("parser");
  fireEvent.click(screen.getByLabelText("Actions for Older task"));
  fireEvent.click(screen.getByRole("button", { name: "Move to harness" }));
  expect(sessions.assignProject).toHaveBeenCalledWith("two", "project");
  fireEvent.click(screen.getByLabelText("Actions for Fix parser"));
  fireEvent.click(screen.getByRole("button", { name: "Unpin" }));
  expect(sessions.pinSession).toHaveBeenCalledWith("one", false);
  fireEvent.click(screen.getAllByRole("button", { name: "Archive" })[0]);
  expect(sessions.archiveSession).toHaveBeenCalledWith("one");
});

it("offers only restore for archived conversation management", () => {
  const sessions = controller();
  sessions.view = "archived";
  sessions.sessions = sessions.sessions.map((session) => ({ ...session, archived: true }));
  render(<SessionPane sessions={sessions} workspaces={[{ workspace_id: "project", root: "/code/harness" }]} />);

  const summary = screen.getByLabelText("Actions for Fix parser");
  fireEvent.click(summary);
  const menu = summary.closest("details");
  expect(menu).not.toBeNull();
  const actions = within(menu!);

  expect(actions.getByRole("button", { name: "Restore" })).toBeVisible();
  expect(actions.queryByRole("button", { name: "Rename" })).not.toBeInTheDocument();
  expect(actions.queryByRole("button", { name: "Unpin" })).not.toBeInTheDocument();
});
