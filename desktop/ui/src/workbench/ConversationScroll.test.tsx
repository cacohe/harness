import { fireEvent, render, screen } from "@testing-library/react";
import type { TimelineInteraction } from "../api/types";
import { ConversationPane } from "./ConversationPane";

it("follows new task activity until the reader scrolls into history", () => {
  function pane(sequence: number) {
    const interaction: TimelineInteraction = {
      kind: "assistant_message", text: String(sequence), sequence_from: sequence, sequence_through: sequence,
    };
    return <ConversationPane timeline={{
      interactions: [interaction], loading: false, loadingOlder: false, error: null,
      hasOlder: false, loadOlder: vi.fn(), refresh: vi.fn(),
    }} currentRun={{ run: null, busy: false, notice: null, submit: vi.fn(), cancel: vi.fn(), decide: vi.fn(), retryFollow: vi.fn() }}
    message="" draftRevision={0} setMessage={vi.fn()} clearMessage={vi.fn()} onAccepted={vi.fn()} />;
  }
  const { rerender } = render(pane(1));
  const scroller = screen.getByRole("region", { name: "Conversation" }).querySelector(".conversation__scroll")!;
  Object.defineProperties(scroller, { clientHeight: { value: 100 }, scrollHeight: { value: 400 } });
  rerender(pane(2));
  expect(scroller.scrollTop).toBeGreaterThanOrEqual(300);
  scroller.scrollTop = 25;
  fireEvent.scroll(scroller);
  rerender(pane(3));
  expect(scroller.scrollTop).toBe(25);
});
