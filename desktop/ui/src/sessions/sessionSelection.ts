import type { SessionView, TaskView } from "../api/types";

const TERMINAL = new Set<TaskView["status"]>(["completed", "failed", "cancelled"]);

export function selectInitialSession(
  sessions: SessionView[],
  tasks: TaskView[],
  rememberedId: string | null,
): string | null {
  const available = sessions.filter((session) => !session.archived);
  const byId = new Map(available.map((session) => [session.session_id, session]));
  const candidates = (predicate: (task: TaskView) => boolean) =>
    tasks
      .filter((task) => predicate(task) && byId.has(task.session_id))
      .map((task) => byId.get(task.session_id) as SessionView);

  const approval = newest(candidates((task) => task.status === "waiting_approval"));
  if (approval) return approval.session_id;
  const active = newest(
    candidates((task) => task.status !== "waiting_approval" && !TERMINAL.has(task.status)),
  );
  if (active) return active.session_id;
  if (rememberedId && byId.has(rememberedId)) return rememberedId;
  return newest(available)?.session_id ?? null;
}

function newest(sessions: SessionView[]): SessionView | null {
  return (
    [...new Map(sessions.map((session) => [session.session_id, session])).values()].sort((a, b) => {
      const difference = time(b.updated_at) - time(a.updated_at);
      return difference || a.session_id.localeCompare(b.session_id);
    })[0] ?? null
  );
}

function time(value: string): number {
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : Number.NEGATIVE_INFINITY;
}
