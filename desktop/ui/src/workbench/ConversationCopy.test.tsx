import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach } from "vitest";
import type { TimelineInteraction } from "../api/types";
import { ConversationPane } from "./ConversationPane";

const interactions: TimelineInteraction[] = [
  { kind: "user_message", text: "  First line\nSecond line  ", sequence_from: 1, sequence_through: 1 },
  { kind: "assistant_message", text: "Answer\nwith details", sequence_from: 2, sequence_through: 2 },
];

function renderConversation() {
  render(<ConversationPane timeline={{
    interactions, loading: false, loadingOlder: false, error: null,
    hasOlder: false, loadOlder: vi.fn(), refresh: vi.fn(),
  }} currentRun={{ run: null, busy: false, notice: null, submit: vi.fn(), cancel: vi.fn(), decide: vi.fn(), retryFollow: vi.fn() }}
  message="" draftRevision={0} setMessage={vi.fn()} clearMessage={vi.fn()} onAccepted={vi.fn()} />);
}

afterEach(() => {
  delete window.harnessDesktop;
});

it("copies the complete user and Harness messages through the desktop clipboard", async () => {
  const copied: string[] = [];
  Object.defineProperty(window, "harnessDesktop", {
    configurable: true,
    value: { copyText: async (text: string) => { copied.push(text); return true; } },
  });
  renderConversation();

  const [user, harness] = screen.getAllByRole("article");
  fireEvent.click(within(user).getByRole("button", { name: "Copy user message" }));
  fireEvent.click(within(harness).getByRole("button", { name: "Copy Harness message" }));

  await waitFor(() => expect(copied).toEqual(["  First line\nSecond line  ", "Answer\nwith details"]));
  expect(await within(user).findByRole("status")).toHaveTextContent("Copied to clipboard");
  expect(await within(harness).findByRole("status")).toHaveTextContent("Copied to clipboard");
  expect(within(user).getByText(/First line/)).toHaveTextContent("First line Second line");
});

it.each([
  { caseName: "write failure", copyText: async () => false },
  { caseName: "bridge rejection", copyText: async () => { throw new Error("clipboard denied"); } },
])("reports $caseName without changing the message", async ({ copyText }) => {
  Object.defineProperty(window, "harnessDesktop", {
    configurable: true,
    value: { copyText },
  });
  renderConversation();
  const [user] = screen.getAllByRole("article");
  fireEvent.click(within(user).getByRole("button", { name: "Copy user message" }));

  expect(await within(user).findByRole("alert")).toHaveTextContent("Could not copy message");
  expect(within(user).getByText(/First line/)).toHaveTextContent("First line Second line");
});
