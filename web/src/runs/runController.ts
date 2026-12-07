import type { ApiClient } from "../api/client";
import { decodeRunView, type RunView } from "../api/types";

export type MutationResult = { run: RunView | null; reconciled: boolean };

export class RunController {
  private run: RunView | null;

  constructor(
    private readonly client: ApiClient,
    private readonly sessionId: string,
    initialRun: RunView | null = null,
  ) {
    this.run = initialRun;
  }

  async refresh(): Promise<RunView | null> {
    this.run = await this.client.requestDecoded(
      "GET",
      `/v1/sessions/${encodeURIComponent(this.sessionId)}/run`,
      decodeRunView,
    );
    return this.run;
  }

  async submit(message: string): Promise<MutationResult & { accepted: boolean }> {
    const submissionId = crypto.randomUUID();
    let posted: RunView | null = null;
    try {
      posted = await this.client.requestDecoded(
        "POST",
        `/v1/sessions/${encodeURIComponent(this.sessionId)}/messages`,
        decodeRunView,
        {
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message, submission_id: submissionId }),
        },
      );
    } catch {
      // A lost response can still mean the service accepted this submission.
    }
    const matches = (candidate: RunView | null) =>
      candidate?.session_id === this.sessionId && candidate.submission_id === submissionId;
    try {
      const current = await this.refresh();
      return { run: current, reconciled: !posted, accepted: matches(posted) || matches(current) };
    } catch (error) {
      if (!matches(posted)) throw error;
      return { run: posted, reconciled: false, accepted: true };
    }
  }

  async cancel(): Promise<MutationResult> {
    if (!this.run) return { run: await this.refresh(), reconciled: true };
    let reconciled = false;
    const query = new URLSearchParams({
      session_id: this.sessionId,
      submission_id: this.run.submission_id,
    });
    try {
      await this.client.requestDecoded(
        "POST",
        `/v1/runs/${encodeURIComponent(this.run.run_id)}/cancel?${query}`,
        decodeRunView,
      );
    } catch {
      reconciled = true;
    }
    return { run: await this.refresh(), reconciled };
  }

  async decide(toolCallId: string, approved: boolean): Promise<MutationResult> {
    if (!this.run) return { run: await this.refresh(), reconciled: true };
    let reconciled = false;
    try {
      await this.client.requestDecoded(
        "POST",
        `/v1/runs/${encodeURIComponent(this.run.run_id)}/approvals/${encodeURIComponent(toolCallId)}`,
        decodeRunView,
        {
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            session_id: this.sessionId,
            submission_id: this.run.submission_id,
            approved,
          }),
        },
      );
    } catch {
      reconciled = true;
    }
    return { run: await this.refresh(), reconciled };
  }
}
