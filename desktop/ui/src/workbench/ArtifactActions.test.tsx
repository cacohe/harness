import { fireEvent, render, screen } from "@testing-library/react";

import { ApiClient } from "../api/client";
import type { RunView } from "../api/types";
import { ArtifactActions } from "./ArtifactActions";

it("previews bounded text through the authenticated artifact route", async () => {
  const fetcher = vi.fn<typeof fetch>().mockResolvedValue(new Response("safe text", { status: 200 }));
  const client = new ApiClient({ token: "token", expiresAt: "2099-01-01T00:00:00Z" }, fetcher);
  const run: RunView = {
    run_id: "run", session_id: "session", submission_id: "submission", status: "completed", terminal: true,
    journal_version: 1, journal_sequence: 1, pending_tool_call_id: null, tool_calls: [], final_text: null,
    final_artifacts: [], truncated: false, failure: null,
  };
  render(<ArtifactActions client={client} run={run} artifact={{ artifact_id: "artifact", media_type: "text/plain", size_bytes: 9, sha256: "hash", name: "notes.txt" }} />);
  fireEvent.click(screen.getByRole("button", { name: "Preview" }));
  expect(await screen.findByLabelText("Preview of notes.txt")).toHaveTextContent("safe text");
  expect(fetcher.mock.calls[0][0]).toContain("/v1/artifacts/artifact/content?");
  expect(new Headers(fetcher.mock.calls[0][1]?.headers).get("Authorization")).toBe("Bearer token");
});
