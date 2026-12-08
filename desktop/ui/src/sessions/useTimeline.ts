import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { ApiClient } from "../api/client";
import { decodeTimelinePage, type TimelineInteraction, type TimelinePage } from "../api/types";

type TimelineState = {
  sessionId: string;
  pages: TimelinePage[];
  loading: boolean;
  loadingOlder: boolean;
  error: string | null;
  usedCursors: Set<number>;
};

export type TimelineController = {
  interactions: TimelineInteraction[];
  loading: boolean;
  loadingOlder: boolean;
  error: string | null;
  hasOlder: boolean;
  loadOlder: () => Promise<void>;
  refresh: () => Promise<void>;
};

export function useTimeline(client: ApiClient, sessionId: string): TimelineController {
  const [state, setState] = useState<TimelineState>({
    sessionId,
    pages: [],
    loading: true,
    loadingOlder: false,
    error: null,
    usedCursors: new Set(),
  });
  const current = state.sessionId === sessionId ? state : null;
  const newestRequest = useRef<AbortController | null>(null);

  const refresh = useCallback(async () => {
    newestRequest.current?.abort();
    const controller = new AbortController();
    newestRequest.current = controller;
    try {
      const page = await client.requestDecoded(
        "GET",
        `/v1/sessions/${encodeURIComponent(sessionId)}/timeline?limit=64`,
        decodeTimelinePage,
        { signal: controller.signal },
      );
      if (controller.signal.aborted) return;
      setState({
        sessionId,
        pages: [page],
        loading: false,
        loadingOlder: false,
        error: null,
        usedCursors: new Set(page.next_before_sequence ? [page.next_before_sequence] : []),
      });
    } catch {
      if (controller.signal.aborted) return;
      setState((value) =>
        value.sessionId === sessionId && value.pages.length > 0
          ? {
              ...value,
              loading: false,
              loadingOlder: false,
              error: "Conversation history could not be refreshed.",
            }
          : {
              sessionId,
              pages: [],
              loading: false,
              loadingOlder: false,
              error: "Conversation history could not be loaded.",
              usedCursors: new Set(),
            },
      );
    } finally {
      if (newestRequest.current === controller) newestRequest.current = null;
    }
  }, [client, sessionId]);

  useEffect(() => {
    const controller = new AbortController();
    newestRequest.current?.abort();
    newestRequest.current = controller;
    void client
      .requestDecoded(
        "GET",
        `/v1/sessions/${encodeURIComponent(sessionId)}/timeline?limit=64`,
        decodeTimelinePage,
        { signal: controller.signal },
      )
      .then(
        (page) => {
          if (controller.signal.aborted) return;
          setState({
            sessionId,
            pages: [page],
            loading: false,
            loadingOlder: false,
            error: null,
            usedCursors: new Set(page.next_before_sequence ? [page.next_before_sequence] : []),
          });
        },
        () => {
          if (controller.signal.aborted) return;
          setState({
            sessionId,
            pages: [],
            loading: false,
            loadingOlder: false,
            error: "Conversation history could not be loaded.",
            usedCursors: new Set(),
          });
        },
      );
    return () => {
      controller.abort();
      newestRequest.current?.abort();
    };
  }, [client, sessionId]);

  const interactions = useMemo(() => {
    if (!current) return [];
    return current.pages
      .flatMap((page) => page.interactions)
      .sort((a, b) => a.sequence_from - b.sequence_from);
  }, [current]);

  const cursor = current?.pages.at(-1)?.next_before_sequence ?? null;
  const loadOlder = useCallback(async () => {
    if (!current || current.loadingOlder || cursor === null) return;
    setState((value) =>
      value.sessionId === sessionId ? { ...value, loadingOlder: true } : value,
    );
    try {
      const page = await client.requestDecoded(
        "GET",
        `/v1/sessions/${encodeURIComponent(sessionId)}/timeline?limit=64&before=${cursor}`,
        decodeTimelinePage,
      );
      setState((value) => {
        if (value.sessionId !== sessionId) return value;
        const oldest = value.pages.at(-1)?.interactions.at(-1);
        const newestAdded = page.interactions[0];
        if (
          (oldest && newestAdded && newestAdded.sequence_through >= oldest.sequence_from) ||
          (page.next_before_sequence !== null && value.usedCursors.has(page.next_before_sequence))
        ) {
          return { ...value, loadingOlder: false, error: "Conversation history cursor was invalid." };
        }
        const usedCursors = new Set(value.usedCursors);
        if (page.next_before_sequence !== null) usedCursors.add(page.next_before_sequence);
        return {
          ...value,
          pages: [...value.pages, page],
          loadingOlder: false,
          usedCursors,
        };
      });
    } catch {
      setState((value) =>
        value.sessionId === sessionId
          ? { ...value, loadingOlder: false, error: "Older history could not be loaded." }
          : value,
      );
    }
  }, [client, current, cursor, sessionId]);

  return {
    interactions,
    loading: current?.loading ?? true,
    loadingOlder: current?.loadingOlder ?? false,
    error: current?.error ?? null,
    hasOlder: cursor !== null,
    loadOlder,
    refresh,
  };
}
