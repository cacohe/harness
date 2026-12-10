import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import type { ApiClient } from "../api/client";
import {
  decodeRunView,
  decodeSessionView,
  decodeSessionsResponse,
  decodeTasksResponse,
  type RunView,
  type SessionView,
  type TaskView,
} from "../api/types";
import { selectInitialSession } from "./sessionSelection";

export const SELECTED_SESSION_KEY = "harness.selected-session";
const PAGE_SIZE = 128;

export type SessionController = {
  loading: boolean;
  error: string | null;
  sessions: SessionView[];
  tasks: TaskView[];
  selectedSessionId: string | null;
  selectedSession: SessionView | null;
  currentRun: RunView | null;
  creating: boolean;
  mutationError: string | null;
  query: string;
  setQuery: (value: string) => void;
  view: "active" | "archived";
  setView: (value: "active" | "archived") => void;
  sort: "recent" | "title";
  setSort: (value: "recent" | "title") => void;
  hasMore: boolean;
  loadMore: () => Promise<void>;
  selectSession: (sessionId: string) => void;
  createSession: (workspaceId?: string) => Promise<void>;
  renameSession: (sessionId: string, title: string) => Promise<void>;
  pinSession: (sessionId: string, pinned: boolean) => Promise<void>;
  archiveSession: (sessionId: string) => Promise<void>;
  restoreSession: (sessionId: string) => Promise<void>;
  assignProject: (sessionId: string, workspaceId: string) => Promise<void>;
  refreshSessionTitle: (sessionId: string) => Promise<void>;
};

function listPath(query: string, view: "active" | "archived", sort: "recent" | "title", before?: string) {
  const params = new URLSearchParams({ limit: String(PAGE_SIZE), sort });
  if (query.trim()) params.set("q", query.trim());
  if (view === "archived") params.set("archived", "true");
  if (before) params.set("before", before);
  return `/v1/sessions?${params}`;
}

export function useSessions(client: ApiClient): SessionController {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [sessions, setSessions] = useState<SessionView[]>([]);
  const [tasks, setTasks] = useState<TaskView[]>([]);
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(null);
  const [selectedSession, setSelectedSession] = useState<SessionView | null>(null);
  const [currentRun, setCurrentRun] = useState<RunView | null>(null);
  const [creating, setCreating] = useState(false);
  const [mutationError, setMutationError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [view, setViewState] = useState<"active" | "archived">("active");
  const [sort, setSort] = useState<"recent" | "title">("recent");
  const [hasMore, setHasMore] = useState(false);
  const generation = useRef(0);
  const initialized = useRef(false);
  const loadedView = useRef<"active" | "archived">("active");
  const observedTasks = useRef(new Map<string, TaskView>());
  const archiveRevision = useRef(0);
  const archivedIds = useRef(new Map<string, number>());
  const filters = useRef({ query, view, sort });
  const listedSessions = useRef(sessions);
  const selectedId = useRef(selectedSessionId);
  useLayoutEffect(() => { filters.current = { query, view, sort }; }, [query, view, sort]);
  useLayoutEffect(() => { listedSessions.current = sessions; }, [sessions]);
  useLayoutEffect(() => { selectedId.current = selectedSessionId; }, [selectedSessionId]);

  const changeView = useCallback((next: "active" | "archived") => {
    if (next === view) return;
    setSessions([]);
    setHasMore(false);
    setSelectedSessionId(null);
    setSelectedSession(null);
    setCurrentRun(null);
    setMutationError(null);
    localStorage.removeItem(SELECTED_SESSION_KEY);
    setViewState(next);
  }, [view]);

  const refreshPage = useCallback(async () => {
    const current = filters.current;
    const path = listPath(current.query, current.view, current.sort);
    const request = ++generation.current;
    const requestArchiveRevision = archiveRevision.current;
    const page = await client.requestDecoded("GET", path, decodeSessionsResponse);
    if (request !== generation.current || path !== listPath(filters.current.query, filters.current.view, filters.current.sort)) return;
    const visible = current.view === "active"
      ? page.filter((session) => (archivedIds.current.get(session.session_id) ?? 0) <= requestArchiveRevision)
      : page;
    setSessions(visible.map((session) => ({ ...session, archived: current.view === "archived" })));
    setHasMore(page.length === PAGE_SIZE);
    loadedView.current = current.view;
  }, [client]);

  const openActiveSession = useCallback((
    record: SessionView,
    options: { clearQuery?: boolean } = {},
  ) => {
    const active = { ...record, archived: false };
    const switchingView = filters.current.view !== "active";
    loadedView.current = "active";
    if (options.clearQuery !== false) setQuery("");
    setViewState("active");
    setSessions((value) => switchingView
      ? [active]
      : [active, ...value.filter((item) => item.session_id !== active.session_id)]);
    if (switchingView) setHasMore(false);
    if (selectedId.current !== active.session_id) setCurrentRun(null);
    setMutationError(null);
    setSelectedSessionId(active.session_id);
    setSelectedSession(active);
    localStorage.setItem(SELECTED_SESSION_KEY, active.session_id);
  }, []);

  useEffect(() => {
    const sequence = generation;
    const request = ++sequence.current;
    const requestArchiveRevision = archiveRevision.current;
    const timer = window.setTimeout(() => {
      const list = client.requestDecoded("GET", listPath(query, view, sort), decodeSessionsResponse);
      const tasksRequest = initialized.current
        ? Promise.resolve(null)
        : client.requestDecoded("GET", "/v1/tasks?limit=128", decodeTasksResponse);
      void Promise.all([list, tasksRequest]).then(([page, taskPage]) => {
        if (request !== sequence.current) return;
        const visible = view === "active"
          ? page.filter((session) => (archivedIds.current.get(session.session_id) ?? 0) <= requestArchiveRevision)
          : page;
        const tagged = visible.map((session) => ({ ...session, archived: view === "archived" }));
        setSessions(tagged);
        setHasMore(page.length === PAGE_SIZE);
        if (taskPage) {
          setTasks(taskPage.tasks);
          observedTasks.current = new Map(taskPage.tasks.map((task) => [task.session_id, task]));
          const selected = selectInitialSession(tagged, taskPage.tasks, localStorage.getItem(SELECTED_SESSION_KEY));
          setSelectedSessionId(selected);
          setSelectedSession(tagged.find((item) => item.session_id === selected) ?? null);
          if (selected) localStorage.setItem(SELECTED_SESSION_KEY, selected);
          else localStorage.removeItem(SELECTED_SESSION_KEY);
        } else if (loadedView.current !== view) {
          setSelectedSessionId(null);
          setSelectedSession(null);
          setCurrentRun(null);
          localStorage.removeItem(SELECTED_SESSION_KEY);
        }
        loadedView.current = view;
        initialized.current = true;
        setLoading(false);
        setError(null);
      }).catch(() => {
        if (request !== sequence.current) return;
        setError("The local service returned invalid session data.");
        setLoading(false);
      });
    }, initialized.current ? 150 : 0);
    return () => { ++sequence.current; window.clearTimeout(timer); };
  }, [client, query, view, sort]);

  useEffect(() => {
    if (loading) return;
    let active = true;
    const timer = window.setInterval(() => {
      void (async () => {
        const updated: TaskView[] = [];
        let before: string | null = null;
        for (let pageIndex = 0; pageIndex < 4; pageIndex += 1) {
          const path: string = `/v1/tasks?limit=128${before ? `&before=${encodeURIComponent(before)}` : ""}`;
          const page = await client.requestDecoded("GET", path, decodeTasksResponse);
          updated.push(...page.tasks);
          before = page.next_cursor;
          if (!before) break;
        }
        if (!active) return;
        const prior = observedTasks.current;
        for (const task of updated) {
          const old = prior.get(task.session_id);
          if (old?.run_id === task.run_id && old.status === task.status) continue;
          const status = task.status === "waiting_approval" ? "approval"
            : task.status === "completed" ? "completed"
            : task.status === "failed" ? "failed" : null;
          if (status) window.harnessDesktop?.notifyRun?.(task.session_id, task.run_id, status);
        }
        observedTasks.current = new Map(updated.map((task) => [task.session_id, task]));
        setTasks(updated);
      })().catch(() => { /* Keep the last known state until the service responds again. */ });
    }, 5000);
    return () => { active = false; window.clearInterval(timer); };
  }, [client, loading]);

  useEffect(() => {
    if (!selectedSessionId) return;
    const controller = new AbortController();
    client.requestDecoded(
      "GET", `/v1/sessions/${encodeURIComponent(selectedSessionId)}/run`, decodeRunView,
      { signal: controller.signal },
    ).then((run) => {
      if (!controller.signal.aborted && (run === null || run.session_id === selectedSessionId)) setCurrentRun(run);
    }).catch(() => {
      if (!controller.signal.aborted) {
        setCurrentRun(null);
        setMutationError("The selected conversation could not be loaded.");
      }
    });
    return () => controller.abort();
  }, [client, selectedSessionId]);

  const selectSession = useCallback((sessionId: string) => {
    function select(found: SessionView) {
      localStorage.setItem(SELECTED_SESSION_KEY, sessionId);
      setCurrentRun(null);
      setMutationError(null);
      setSelectedSessionId(sessionId);
      setSelectedSession(found);
    }
    const loaded = sessions.find((session) => session.session_id === sessionId);
    if (loaded) { select(loaded); return; }
    void client.requestDecoded("GET", `/v1/sessions/${encodeURIComponent(sessionId)}`, decodeSessionView).then((found) => {
      openActiveSession(found);
    }).catch(() => setMutationError("Conversation could not be opened."));
  }, [client, openActiveSession, sessions]);

  const loadMore = useCallback(async () => {
    if (!hasMore || !sessions.length) return;
    const request = generation.current;
    const requestArchiveRevision = archiveRevision.current;
    try {
      const page = await client.requestDecoded("GET", listPath(query, view, sort, sessions.at(-1)?.session_id), decodeSessionsResponse);
      if (request !== generation.current) return;
      const visible = view === "active"
        ? page.filter((session) => (archivedIds.current.get(session.session_id) ?? 0) <= requestArchiveRevision)
        : page;
      setSessions((value) => [...value, ...visible.map((session) => ({ ...session, archived: view === "archived" }))]);
      setHasMore(page.length === PAGE_SIZE);
    } catch {
      setMutationError("More sessions could not be loaded.");
    }
  }, [client, hasMore, query, sessions, sort, view]);

  const refreshSessionTitle = useCallback(async (sessionId: string) => {
    try {
      const updated = await client.requestDecoded("GET", `/v1/sessions/${encodeURIComponent(sessionId)}`, decodeSessionView);
      setSessions((value) => value.map((session) => session.session_id === sessionId ? { ...updated, archived: session.archived } : session));
      setSelectedSession((value) => value?.session_id === sessionId ? { ...updated, archived: value.archived } : value);
      await refreshPage();
    } catch {
      // The next search or launch will reload the derived title.
    }
  }, [client, refreshPage]);

  const createSession = useCallback(async (workspaceId?: string) => {
    if (creating) return;
    setCreating(true);
    setMutationError(null);
    try {
      const created = await client.requestDecoded("POST", "/v1/sessions", decodeSessionView, {
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(workspaceId ? { workspace_id: workspaceId } : {}),
      });
      openActiveSession(created);
    } catch {
      setMutationError("A new session could not be created.");
    } finally {
      setCreating(false);
    }
  }, [client, creating, openActiveSession]);

  const patch = useCallback(async (sessionId: string, payload: Record<string, unknown>, failure: string) => {
    setMutationError(null);
    let updated: SessionView;
    try {
      updated = await client.requestDecoded("PATCH", `/v1/sessions/${encodeURIComponent(sessionId)}`, decodeSessionView, {
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
      });
    } catch {
      setMutationError(failure);
      return;
    }
    setSelectedSession((value) => value?.session_id === sessionId ? { ...updated, archived: value.archived } : value);
    try {
      await refreshPage();
    } catch {
      setMutationError("Conversation updated, but the list could not be refreshed.");
    }
  }, [client, refreshPage]);

  const renameSession = useCallback((id: string, title: string) => patch(id, { title }, "Session could not be renamed."), [patch]);
  const pinSession = useCallback((id: string, pinned: boolean) => patch(id, { pinned }, "Session pin could not be changed."), [patch]);
  const assignProject = useCallback((id: string, workspaceId: string) => patch(id, { workspace_id: workspaceId }, "Project could not be assigned."), [patch]);

  const archiveSession = useCallback(async (id: string) => {
    setMutationError(null);
    try {
      await client.request("POST", `/v1/sessions/${encodeURIComponent(id)}/archive`);
    } catch {
      setMutationError("Session could not be archived. Finish its run first.");
      return;
    }
    archivedIds.current.set(id, ++archiveRevision.current);
    if (filters.current.view === "active") {
      const current = listedSessions.current;
      const remaining = current.filter((item) => item.session_id !== id);
      setSessions(remaining);
      if (selectedId.current === id) {
        const archived = current.find((item) => item.session_id === id);
        const next = remaining.find((item) => item.workspace_id === archived?.workspace_id)?.session_id
          ?? remaining[0]?.session_id ?? null;
        setSelectedSessionId(next);
        setSelectedSession(remaining.find((item) => item.session_id === next) ?? null);
        setCurrentRun(null);
        if (next) localStorage.setItem(SELECTED_SESSION_KEY, next);
        else localStorage.removeItem(SELECTED_SESSION_KEY);
      }
      return;
    }
    try {
      await refreshPage();
    } catch {
      setMutationError("Session archived, but the list could not be refreshed.");
    }
  }, [client, refreshPage]);

  const restoreSession = useCallback(async (id: string) => {
    setMutationError(null);
    try {
      await client.request("POST", `/v1/sessions/${encodeURIComponent(id)}/restore`);
      const restored = sessions.find((item) => item.session_id === id);
      if (restored) {
        archivedIds.current.delete(id);
        openActiveSession(restored, { clearQuery: false });
      }
    } catch {
      setMutationError("Session could not be restored.");
    }
  }, [client, openActiveSession, sessions]);

  return {
    loading, error, sessions, tasks, selectedSessionId, selectedSession, currentRun, creating, mutationError,
    query, setQuery, view, setView: changeView, sort, setSort, hasMore, loadMore,
    selectSession, createSession, renameSession, pinSession, archiveSession, restoreSession,
    assignProject, refreshSessionTitle,
  };
}
