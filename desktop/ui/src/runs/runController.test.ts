import { ApiClient } from "../api/client";
import type { DesktopSession } from "../api/schema";
import type { RunStatus, RunView } from "../api/types";
import { RunController } from "./runController";

const credential: DesktopSession = { token: "token", expiresAt: "2099-01-01T00:00:00Z" };

function run(status: RunStatus = "running"): RunView {
  return {
    run_id: "run",
    session_id: "session",
    submission_id: "submission",
    status,
    terminal: status === "completed",
    journal_version: 1,
    journal_sequence: 2,
    pending_tool_call_id: null,
    tool_calls: [],
    final_text: status === "completed" ? "done" : null,
    final_artifacts: [],
    truncated: false,
    failure: null,
  };
}

function json(value: unknown, status = 200): Response {
  return new Response(JSON.stringify(value), { status });
}

describe("RunController", () => {
  it("uses one stable submission id, never retries POST, and reconciles an ambiguous failure", async () => {
    const bodies: string[] = [];
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, init) => {
      if (init?.method === "POST") {
        bodies.push(String(init.body));
        throw new TypeError("connection dropped after commit");
      }
      if (String(url).includes("/run")) return json(run("completed"));
      throw new Error(`unexpected ${String(url)}`);
    });
    const controller = new RunController(new ApiClient(credential, fetcher), "session");

    const result = await controller.submit("hello");

    expect(result.run?.status).toBe("completed");
    expect(result.reconciled).toBe(true);
    expect(result.accepted).toBe(false);
    expect(fetcher.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(1);
    const body = JSON.parse(bodies[0]) as { message: string; submission_id: string };
    expect(body.message).toBe("hello");
    expect(body.submission_id).toMatch(/^[0-9a-f-]{36}$/);
  });

  it("refreshes after a 409 cancel conflict without replaying cancellation", async () => {
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (_url, init) => {
      if (init?.method === "POST") {
        return json({ error: { code: "run_conflict", message: "changed" } }, 409);
      }
      return json(run("completed"));
    });
    const controller = new RunController(new ApiClient(credential, fetcher), "session", run());

    const result = await controller.cancel();

    expect(result.run?.status).toBe("completed");
    expect(result.reconciled).toBe(true);
    expect(fetcher.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(1);
  });
});
