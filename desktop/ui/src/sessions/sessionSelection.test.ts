import type { SessionView, TaskView } from "../api/types";
import { selectInitialSession } from "./sessionSelection";

function session(id: string, updatedAt: string, archived = false): SessionView {
  return {
    session_id: id,
    profile_id: "default",
    title: id,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: updatedAt,
    archived,
    workspace_id: null,
    pinned: false,
  };
}

function task(sessionId: string, status: TaskView["status"]): TaskView {
  return {
    session_id: sessionId,
    run_id: `run-${sessionId}`,
    submission_id: `submission-${sessionId}`,
    status,
  };
}

describe("selectInitialSession", () => {
  const sessions = [
    session("old", "2026-12-01T01:00:00Z"),
    session("active", "2026-12-01T02:00:00Z"),
    session("approval-old", "2026-12-01T03:00:00Z"),
    session("approval-new", "2026-12-01T04:00:00Z"),
    session("newest", "2026-12-01T05:00:00Z"),
  ];

  it("prioritizes newest approval, active, remembered, then newest", () => {
    expect(
      selectInitialSession(
        sessions,
        [task("active", "running"), task("approval-old", "waiting_approval"), task("approval-new", "waiting_approval")],
        "old",
      ),
    ).toBe("approval-new");
    expect(selectInitialSession(sessions, [task("active", "created")], "old")).toBe("active");
    expect(selectInitialSession(sessions, [task("newest", "completed")], "old")).toBe("old");
    expect(selectInitialSession(sessions, [], null)).toBe("newest");
    expect(selectInitialSession([], [], "old")).toBeNull();
  });

  it("ignores missing and archived remembered sessions", () => {
    const values = [...sessions, session("archived", "2026-12-01T06:00:00Z", true)];
    expect(selectInitialSession(values, [], "missing")).toBe("newest");
    expect(selectInitialSession(values, [], "archived")).toBe("newest");
  });

  it("uses a stable id tie break and treats malformed timestamps as oldest", () => {
    const values = [
      session("z", "2026-12-01T05:00:00Z"),
      session("a", "2026-12-01T05:00:00Z"),
      session("broken", "not-a-date"),
    ];
    expect(selectInitialSession(values, [], null)).toBe("a");
    expect(
      selectInitialSession(values, [task("z", "running"), task("a", "running")], null),
    ).toBe("a");
  });

  it("recomputes deterministically when task state refreshes", () => {
    expect(selectInitialSession(sessions, [], "old")).toBe("old");
    expect(selectInitialSession(sessions, [task("approval-new", "waiting_approval")], "old")).toBe(
      "approval-new",
    );
  });
});
