import { useEffect, useRef, useState } from "react";

import type { ApiClient } from "../api/client";
import { followRun } from "../api/sse";
import type { RunView } from "../api/types";
import { RunController } from "./runController";

export type CurrentRunController = {
  run: RunView | null;
  busy: boolean;
  notice: string | null;
  submit: (message: string) => Promise<void>;
  cancel: () => Promise<void>;
  decide: (approved: boolean) => Promise<void>;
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
  const authoritativeRun = initialRun?.session_id === sessionId ? initialRun : null;
  const run = override === undefined ? authoritativeRun : override;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      followerRef.current?.abort();
    };
  }, []);

  async function follow(current: RunView) {
    if (
      !mountedRef.current ||
      current.terminal ||
      current.status === "waiting_approval"
    ) return;
    followerRef.current?.abort();
    const controller = new AbortController();
    followerRef.current = controller;
    try {
      const settled = await followRun(
        client,
        {
          sessionId,
          runId: current.run_id,
          submissionId: current.submission_id,
        },
        null,
        controller.signal,
      );
      if (!mountedRef.current || controller.signal.aborted) return;
      setOverride(settled);
      await refreshTimeline();
    } catch {
      if (!controller.signal.aborted && mountedRef.current) {
        setNotice("Live updates paused; refresh the run to reconcile.");
      }
    } finally {
      if (followerRef.current === controller) followerRef.current = null;
    }
  }

  async function accept(result: RunView | null) {
    if (!mountedRef.current) return;
    setOverride(result);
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
      if (result.reconciled && mountedRef.current) {
        setNotice("The submission outcome was reconciled with the service.");
      }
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
    } finally {
      if (mountedRef.current) setBusy(false);
    }
  }

  return { run, busy, notice, submit, cancel, decide };
}
