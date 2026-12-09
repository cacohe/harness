import { useEffect, useEffectEvent, useRef, useState } from "react";

import type { ApiClient } from "../api/client";
import { followRun } from "../api/sse";
import { decodeRunView, type RunView } from "../api/types";
import { RunController } from "./runController";

export type CurrentRunController = {
  run: RunView | null;
  busy: boolean;
  notice: string | null;
  submit: (message: string) => Promise<boolean>;
  cancel: () => Promise<void>;
  decide: (approved: boolean) => Promise<void>;
  retryFollow: () => Promise<void>;
};

export function useCurrentRun(
  client: ApiClient,
  sessionId: string,
  initialRun: RunView | null,
  refreshTimeline: () => Promise<void>,
): CurrentRunController {
  const [override, setOverride] = useState<RunView | null | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const mountedRef = useRef(true);
  const followerRef = useRef<AbortController | null>(null);
  const notifiedRef = useRef("");
  const lastTimelineRef = useRef({ runId: "", sequence: -1 });
  const authoritativeRun = initialRun?.session_id === sessionId ? initialRun : null;
  const run = override === undefined ? authoritativeRun : override;

  function notify(projection: RunView) {
    const status = projection.status === "waiting_approval" ? "approval"
      : projection.status === "completed" ? "completed"
      : projection.status === "failed" ? "failed" : null;
    const key = `${projection.run_id}:${status}`;
    if (status && notifiedRef.current !== key) {
      notifiedRef.current = key;
      window.harnessDesktop?.notifyRun?.(sessionId, projection.run_id, status);
    }
  }

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      followerRef.current?.abort();
    };
  }, []);

  function follow(current: RunView) {
    if (
      !mountedRef.current ||
      current.terminal ||
      current.status === "waiting_approval"
    ) return;
    followerRef.current?.abort();
    const controller = new AbortController();
    followerRef.current = controller;
    void followRun(
      client,
      { sessionId, runId: current.run_id, submissionId: current.submission_id },
      null,
      controller.signal,
      (projection) => {
        if (!mountedRef.current || controller.signal.aborted) return;
        notify(projection);
        if (!projection.terminal && projection.status !== "waiting_approval"
          && (lastTimelineRef.current.runId !== projection.run_id || projection.journal_sequence > lastTimelineRef.current.sequence)) {
          lastTimelineRef.current = { runId: projection.run_id, sequence: projection.journal_sequence };
          void refreshTimeline();
        }
        setOverride((previous) => {
          if (!previous || previous.run_id !== projection.run_id) return projection;
          if (projection.journal_version < previous.journal_version
            || projection.journal_version === previous.journal_version && projection.journal_sequence <= previous.journal_sequence) return previous;
          return projection;
        });
      },
    ).then(async (settled) => {
      if (!mountedRef.current || controller.signal.aborted) return;
      setOverride(settled);
      notify(settled);
      await refreshTimeline();
    }).catch(() => {
      if (!controller.signal.aborted && mountedRef.current) {
        setNotice("Live updates paused. Retry to reconnect.");
      }
    }).finally(() => {
      if (followerRef.current === controller) followerRef.current = null;
    });
  }

  const followRestored = useEffectEvent(() => {
    if (authoritativeRun && override === undefined) void follow(authoritativeRun);
  });
  useEffect(() => {
    followRestored();
  }, [authoritativeRun?.run_id, authoritativeRun?.status]);

  async function accept(result: RunView | null) {
    if (!mountedRef.current) return;
    followerRef.current?.abort();
    setOverride(result);
    if (result) notify(result);
    await refreshTimeline();
    if (!mountedRef.current) return;
    if (result) void follow(result);
  }

  async function submit(message: string) {
    setBusy(true);
    setNotice(null);
    try {
      const result = await new RunController(client, sessionId, run).submit(message);
      await accept(result.run);
      if (mountedRef.current && !result.accepted) {
        setNotice("Send could not be confirmed. Check the conversation before sending again.");
      }
      return result.accepted;
    } catch {
      if (mountedRef.current) {
        setNotice("Send could not be confirmed. Check the conversation before sending again.");
      }
      return false;
    } finally {
      if (mountedRef.current) setBusy(false);
    }
  }

  async function cancel() {
    setBusy(true);
    setNotice(null);
    try {
      const result = await new RunController(client, sessionId, run).cancel();
      await accept(result.run);
      if (result.reconciled && mountedRef.current) {
        setNotice("Cancellation was reconciled with the current run state.");
      }
    } catch {
      if (mountedRef.current) setNotice("Cancellation could not be confirmed. Reopen this session to check the run.");
    } finally {
      if (mountedRef.current) setBusy(false);
    }
  }

  async function decide(approved: boolean) {
    if (!run?.pending_tool_call_id) return;
    setBusy(true);
    setNotice(null);
    try {
      const result = await new RunController(client, sessionId, run).decide(
        run.pending_tool_call_id,
        approved,
      );
      await accept(result.run);
      if (result.reconciled && mountedRef.current) {
        setNotice("The approval outcome was reconciled with the service.");
      }
    } catch {
      if (mountedRef.current) setNotice("Your decision could not be confirmed. Reopen this session to check the approval.");
    } finally {
      if (mountedRef.current) setBusy(false);
    }
  }

  async function retryFollow() {
    setNotice(null);
    try {
      const latest = await client.requestDecoded(
        "GET", `/v1/sessions/${encodeURIComponent(sessionId)}/run`,
        decodeRunView,
      );
      if (!mountedRef.current) return;
      setOverride(latest);
      await refreshTimeline();
      if (latest) follow(latest);
    } catch {
      if (mountedRef.current) setNotice("Live updates paused. Retry to reconnect.");
    }
  }

  return { run, busy, notice, submit, cancel, decide, retryFollow };
}
