import { useCallback, useEffect, useRef, useState } from "react";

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

export type SessionController = {
  loading: boolean;
  error: string | null;
  sessions: SessionView[];
  tasks: TaskView[];
  selectedSessionId: string | null;
  currentRun: RunView | null;
  creating: boolean;
  mutationError: string | null;
  selectSession: (sessionId: string) => void;
  createSession: () => Promise<void>;
  refreshSessionTitle: (sessionId: string) => Promise<void>;
};

export function useSessions(client: ApiClient): SessionController {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [sessions, setSessions] = useState<SessionView[]>([]);
  const [tasks, setTasks] = useState<TaskView[]>([]);
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(null);
  const [currentRun, setCurrentRun] = useState<RunView | null>(null);
  const [creating, setCreating] = useState(false);
  const [mutationError, setMutationError] = useState<string | null>(null);
  const loadRef = useRef<
    Promise<[SessionView[], { tasks: TaskView[]; next_cursor: string | null }]>
  >(null);

  useEffect(() => {
    let active = true;
    loadRef.current ??= Promise.all([
      client.requestDecoded("GET", "/v1/sessions?limit=128", decodeSessionsResponse),
      client.requestDecoded("GET", "/v1/tasks?limit=128", decodeTasksResponse),
    ]);
    loadRef.current.then(
      ([loadedSessions, taskPage]) => {
        if (!active) return;
        const selected = selectInitialSession(
          loadedSessions,
          taskPage.tasks,
          localStorage.getItem(SELECTED_SESSION_KEY),
        );
        setSessions(loadedSessions);
        setTasks(taskPage.tasks);
        setSelectedSessionId(selected);
        if (selected) localStorage.setItem(SELECTED_SESSION_KEY, selected);
        else localStorage.removeItem(SELECTED_SESSION_KEY);
        setLoading(false);
      },
      () => {
        if (!active) return;
        setError("The local service returned invalid session data.");
        setLoading(false);
      },
    );
    return () => {
      active = false;
    };
  }, [client]);

  useEffect(() => {
    if (!selectedSessionId) return;
    const controller = new AbortController();
    client
      .requestDecoded(
        "GET",
        `/v1/sessions/${encodeURIComponent(selectedSessionId)}/run`,
        decodeRunView,
        { signal: controller.signal },
      )
      .then(
        (run) => {
          if (
            !controller.signal.aborted &&
            (run === null || run.session_id === selectedSessionId)
          ) {
            setCurrentRun(run);
          }
        },
        () => {
          if (!controller.signal.aborted) setError("The selected session could not be loaded.");
        },
      );
    return () => controller.abort();
  }, [client, selectedSessionId]);

  const selectSession = useCallback(
    (sessionId: string) => {
      if (!sessions.some((session) => session.session_id === sessionId && !session.archived)) return;
      localStorage.setItem(SELECTED_SESSION_KEY, sessionId);
      setCurrentRun(null);
      setSelectedSessionId(sessionId);
    },
    [sessions],
  );

  const refreshSessionTitle = useCallback(async (sessionId: string) => {
    try {
      const page = await client.requestDecoded("GET", "/v1/sessions?limit=128", decodeSessionsResponse);
      const updated = page.find((session) => session.session_id === sessionId);
      if (updated) {
        setSessions((value) => value.map((session) =>
          session.session_id === sessionId ? updated : session,
        ));
      }
    } catch {
      // Titles will also be loaded on the next workbench launch.
    }
  }, [client]);

  const createSession = useCallback(async () => {
    if (creating) return;
    setCreating(true);
    setMutationError(null);
    try {
      const created = await client.requestDecoded(
        "POST",
        "/v1/sessions",
        decodeSessionView,
        {
          headers: { "Content-Type": "application/json" },
          body: "{}",
        },
      );
      setSessions((value) => [created, ...value.filter((item) => item.session_id !== created.session_id)]);
      setCurrentRun(null);
      setSelectedSessionId(created.session_id);
      localStorage.setItem(SELECTED_SESSION_KEY, created.session_id);
    } catch {
      setMutationError("A new session could not be created.");
    } finally {
      setCreating(false);
    }
  }, [client, creating]);

  return {
    loading,
    error,
    sessions,
    tasks,
    selectedSessionId,
    currentRun,
    creating,
    mutationError,
    selectSession,
    createSession,
    refreshSessionTitle,
  };
}
