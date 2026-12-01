import { useState } from "react";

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
};

export function useCurrentRun(
  client: ApiClient,
  sessionId: string,
  initialRun: RunView | null,
): CurrentRunController {
  const [override, setOverride] = useState<RunView | null | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const run = override === undefined ? initialRun : override;
  async function submit(message: string) {
    setBusy(true);
    setNotice(null);
    try {
      const result = await new RunController(client, sessionId, run).submit(message);
      setOverride(result.run);
      if (result.reconciled) setNotice("The submission outcome was reconciled with the service.");
      if (result.run && !result.run.terminal) {
        const controller = new AbortController();
        void followRun(
          client,
          {
            sessionId,
            runId: result.run.run_id,
            submissionId: result.run.submission_id,
          },
          null,
          controller.signal,
        ).then(setOverride, () => setNotice("Live updates paused; refresh the run to reconcile."));
      }
    } finally {
      setBusy(false);
    }
  }

  async function cancel() {
    setBusy(true);
    setNotice(null);
    try {
      const result = await new RunController(client, sessionId, run).cancel();
      setOverride(result.run);
      if (result.reconciled) setNotice("Cancellation was reconciled with the current run state.");
    } finally {
      setBusy(false);
    }
  }

  return { run, busy, notice, submit, cancel };
}
