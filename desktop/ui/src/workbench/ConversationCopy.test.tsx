import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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
  vi.useRealTimers();
});

it("places icon-only copy actions beside the user bubble and below the assistant response", () => {
  renderConversation();
  const [user, harness] = screen.getAllByRole("article");
  const userAction = within(user).getByRole("button", { name: "Copy user message" });
  const harnessAction = within(harness).getByRole("button", { name: "Copy Harness message" });

  expect(userAction).toHaveAttribute("title", "Copy message");
  expect(harnessAction).toHaveAttribute("title", "Copy message");
  expect(userAction).not.toHaveTextContent("Copy");
  expect(harnessAction).not.toHaveTextContent("Copy");
  expect(userAction.querySelector("svg")).toBeInTheDocument();
  expect(harnessAction.querySelector("svg")).toBeInTheDocument();
  expect(userAction.parentElement).toHaveClass("interaction__actions--user");
  expect(harnessAction.parentElement).toHaveClass("interaction__actions--assistant");
  expect(harnessAction.parentElement?.previousElementSibling).toHaveTextContent("Answer with details");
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
  expect(within(user).getByRole("button", { name: "Copy user message" })).toHaveAttribute("data-copy-state", "copied");
  expect(within(harness).getByRole("button", { name: "Copy Harness message" })).toHaveAttribute("data-copy-state", "copied");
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
  expect(within(user).getByRole("button", { name: "Copy user message" })).toHaveAttribute("data-copy-state", "failed");
  expect(within(user).getByText(/First line/)).toHaveTextContent("First line Second line");
});

it("restores the copy icon after the brief success state", async () => {
  Object.defineProperty(window, "harnessDesktop", { configurable: true, value: { copyText: async () => true } });
  vi.useFakeTimers();
  renderConversation();
  const [user] = screen.getAllByRole("article");
  const button = within(user).getByRole("button", { name: "Copy user message" });
  const announcement = within(user).getByRole("status");
  expect(announcement).toBeEmptyDOMElement();

  await act(async () => { fireEvent.click(button); });
  expect(button).toHaveAttribute("data-copy-state", "copied");
  expect(within(user).getByRole("status")).toBe(announcement);
  await act(async () => { vi.advanceTimersByTime(2000); });
  expect(button).toHaveAttribute("data-copy-state", "idle");
  expect(announcement).toBeEmptyDOMElement();
});

it("announces each repeated copy attempt and result", async () => {
  const copyText = vi.fn().mockResolvedValue(true);
  Object.defineProperty(window, "harnessDesktop", { configurable: true, value: { copyText } });
  renderConversation();
  const [user] = screen.getAllByRole("article");
  const button = within(user).getByRole("button", { name: "Copy user message" });

  fireEvent.click(button);
  expect(await within(user).findByRole("status")).toHaveTextContent("Copied to clipboard");
  fireEvent.click(button);
  expect(within(user).getByRole("status")).toHaveTextContent("Copying message");
  await waitFor(() => expect(within(user).getByRole("status")).toHaveTextContent("Copied to clipboard"));
  expect(copyText).toHaveBeenCalledTimes(2);
});

it("ignores an older copy result when a newer request finishes first", async () => {
  const pending: Array<{ resolve(value: boolean): void }> = [];
  const copyText = vi.fn(() => new Promise<boolean>((resolve) => pending.push({ resolve })));
  Object.defineProperty(window, "harnessDesktop", { configurable: true, value: { copyText } });
  renderConversation();
  const [user] = screen.getAllByRole("article");
  const button = within(user).getByRole("button", { name: "Copy user message" });

  fireEvent.click(button);
  fireEvent.click(button);
  expect(pending).toHaveLength(2);
  await act(async () => pending[1].resolve(true));
  expect(within(user).getByRole("status")).toHaveTextContent("Copied to clipboard");
  await act(async () => pending[0].resolve(false));
  expect(within(user).getByRole("status")).toHaveTextContent("Copied to clipboard");
});
