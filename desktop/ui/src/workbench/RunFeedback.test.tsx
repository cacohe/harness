import { fireEvent, render, screen } from "@testing-library/react";
import type { RunView } from "../api/types";
import { RunFeedback, ToolBatch } from "./RunFeedback";

const run: RunView = {
  run_id: "run", session_id: "session", submission_id: "submission",
  status: "completed", terminal: true, journal_version: 1, journal_sequence: 1,
  pending_tool_call_id: null, tool_calls: [], final_text: null, final_artifacts: [],
  truncated: false, failure: null,
};
const controller = { run, busy: false, decide: vi.fn() };

it.each([
  ["model_credential_missing", /add your API key/i],
  ["model_authentication_failed", /rejected the model credential/i],
  ["model_connection_failed", /endpoint and network/i],
  ["model_timed_out", /took too long/i],
  ["model_not_found", /check the model name/i],
  ["model_failed", /check the model settings/i],
] as const)("gives a safe recovery step for %s at the failed turn", (code, advice) => {
  render(<RunFeedback currentRun={{ ...controller, run: { ...run, status: "failed",
    failure: { code, message: "unsafe raw detail" } } }} />);
  expect(screen.getByRole("alert")).toHaveTextContent(advice);
  expect(screen.queryByText(/unsafe raw detail/)).toBeNull();
});

it("opens in-app model settings for a model failure", () => {
  const onOpenModelSettings = vi.fn();
  render(<RunFeedback onOpenModelSettings={onOpenModelSettings} currentRun={{ ...controller, run: {
    ...run, status: "failed", failure: { code: "model_failed", message: "unsafe" },
  } }} />);

  fireEvent.click(screen.getByRole("button", { name: "Open model settings" }));

  expect(onOpenModelSettings).toHaveBeenCalledOnce();
});

it("shows completion and the result artifact beside the conversation", () => {
  render(<RunFeedback currentRun={{ ...controller, run: { ...run, final_artifacts: [{
    artifact_id: "123", media_type: "text/plain", size_bytes: 12, sha256: "456", name: "report.txt",
  }] } }} />);
  expect(screen.getByRole("status")).toHaveTextContent(/completed/i);
  expect(screen.getByText(/report.txt/)).toBeVisible();
});

it("lets the user decide on the specific requested change", () => {
  render(<RunFeedback currentRun={{ ...controller, run: { ...run, status: "waiting_approval",
    terminal: false, pending_tool_call_id: "call", tool_calls: [{
      tool_call_id: "call", name: "apply_patch", approval_scope: "workspace", workspace_id: "project",
      approval_preview: { operation: "write", resource: "notes.txt" }, approved: null,
      requires_approval: true, settled: false,
    }] } }} />);
  expect(screen.getByText("notes.txt")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Deny" }));
  expect(controller.decide).toHaveBeenCalledWith(false);
});

it("pairs each committed tool result with its tool and available output", () => {
  render(<ToolBatch interaction={{ kind: "tool_batch", sequence_from: 1, sequence_through: 3,
    text: null, tools: [{ tool_call_id: "a", name: "read_file", status: "succeeded",
      summary: "Read the report", artifact_ids: ["file"] }] }} />);
  expect(screen.getByRole("listitem")).toHaveTextContent(/read_file.*succeeded.*Read the report.*1 artifact/i);
});
