import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { TimelineInteraction } from "../api/types";
import type { TimelineController } from "../sessions/useTimeline";
import type { CurrentRunController } from "../runs/useCurrentRun";
import type { ApiClient } from "../api/client";

import { RunFeedback, ToolBatch } from "./RunFeedback";

type ConversationProps = {
  timeline: TimelineController;
  currentRun: CurrentRunController;
  message: string;
  draftRevision: number;
  setMessage: (message: string) => void;
  clearMessage: (revision: number) => void;
  onAccepted: () => void;
  onOpenModelSettings?: () => void;
  client?: ApiClient;
  model?: string;
  project?: string;
  readOnlyReason?: string;
};

export function ConversationPane({ timeline, currentRun, message, draftRevision, setMessage, clearMessage, onAccepted, onOpenModelSettings, client, model, project, readOnlyReason }: ConversationProps) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const pinnedToBottom = useRef(true);
  const latestSequence = timeline.interactions.at(-1)?.sequence_through;
  const canSend = !readOnlyReason && !currentRun.busy && (!currentRun.run || currentRun.run.terminal);
  const seenToolIds = new Set(timeline.interactions.flatMap((interaction) => interaction.kind === "tool_batch" ? interaction.tools.map((tool) => tool.tool_call_id) : []));

  useLayoutEffect(() => {
    const container = scrollRef.current;
    if (container && pinnedToBottom.current) container.scrollTop = container.scrollHeight;
  }, [latestSequence, currentRun.run?.run_id, currentRun.run?.journal_version]);

  async function loadOlder() {
    const container = scrollRef.current;
    pinnedToBottom.current = false;
    const priorHeight = container?.scrollHeight ?? 0;
    await timeline.loadOlder();
    requestAnimationFrame(() => {
      if (container) container.scrollTop += container.scrollHeight - priorHeight;
    });
  }

  return (
    <section className="conversation" aria-label="Conversation">
      <div className="conversation__scroll" ref={scrollRef} onScroll={(event) => {
        const container = event.currentTarget;
        pinnedToBottom.current = container.scrollHeight - container.scrollTop - container.clientHeight <= 32;
      }}>
        {timeline.hasOlder ? (
          <button type="button" className="load-older" onClick={() => void loadOlder()} disabled={timeline.loadingOlder}>
            {timeline.loadingOlder ? "Loading…" : "Load older messages"}
          </button>
        ) : null}
        {timeline.loading ? <p role="status">Loading conversation…</p> : null}
        {timeline.error ? (
          <>
            <p role="alert">{timeline.error}</p>
            <button type="button" onClick={() => void timeline.refresh()}>Retry history</button>
          </>
        ) : null}
        <div className="conversation__timeline">
          {!timeline.loading && !timeline.error && !timeline.interactions.length && !currentRun.run ? (
            <div className="conversation__empty"><span aria-hidden="true">&lt;/&gt;</span><h2>What would you like to work on?</h2><p>Ask Harness to explore your code, make changes, or help with a task.</p></div>
          ) : null}
          {timeline.interactions.map((interaction) => (
            <Interaction key={`${interaction.sequence_from}-${interaction.sequence_through}`} interaction={interaction} />
          ))}
          <RunFeedback currentRun={currentRun} onOpenModelSettings={onOpenModelSettings} seenToolIds={seenToolIds} client={client} />
        </div>
      </div>
      <form className="composer" onSubmit={(event) => {
        event.preventDefault();
        const submitted = message.trim();
        if (!submitted || !canSend) return;
        const submittedRevision = draftRevision;
        pinnedToBottom.current = true;
        void currentRun.submit(submitted).then((accepted) => {
          if (accepted) {
            clearMessage(submittedRevision);
            onAccepted();
          }
        });
      }}>
        {readOnlyReason ? <p role="status" className="composer__read-only">{readOnlyReason}</p> : null}
        {project || model ? <div className="composer__context"><span>{project || "No project"}{project && project !== "Unassigned" ? " · shared checkout" : ""}</span>{model ? <span>{model}</span> : null}</div> : null}
        <label htmlFor="message">Message</label>
        <textarea id="message" rows={3} placeholder="Message Harness…" value={message} disabled={!!readOnlyReason} onChange={(event) => setMessage(event.target.value)}
          onKeyDown={(event) => {
            if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing || event.keyCode === 229) return;
            event.preventDefault();
            if (canSend && message.trim()) event.currentTarget.form?.requestSubmit();
          }} />
        <p className="composer__hint">Enter to send · Shift+Enter for a new line</p>
        <button type="submit" disabled={!canSend || !message.trim()}>Send</button>
        {currentRun.notice ? <p role="status">{currentRun.notice}{currentRun.notice.startsWith("Live updates paused") ? <button type="button" onClick={() => void currentRun.retryFollow()}>Retry live updates</button> : null}</p> : null}
      </form>
    </section>
  );
}

function Interaction({ interaction }: { interaction: TimelineInteraction }) {
  const [copyStatus, setCopyStatus] = useState<"idle" | "copying" | "copied" | "failed">("idle");
  const copyRequestId = useRef(0);
  const resetTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => {
    copyRequestId.current += 1;
    if (resetTimer.current !== null) clearTimeout(resetTimer.current);
  }, []);
  if (interaction.kind === "tool_batch") {
    return <ToolBatch interaction={interaction} />;
  }
  const role = interaction.kind === "user_message" ? "user" : "Harness";
  const text = interaction.text;

  async function copyMessage() {
    const requestId = ++copyRequestId.current;
    if (resetTimer.current !== null) clearTimeout(resetTimer.current);
    setCopyStatus("copying");
    let copied: boolean;
    try {
      copied = await window.harnessDesktop?.copyText(text) ?? false;
    } catch {
      copied = false;
    }
    if (requestId !== copyRequestId.current) return;
    setCopyStatus(copied ? "copied" : "failed");
    resetTimer.current = setTimeout(() => {
      if (requestId === copyRequestId.current) setCopyStatus("idle");
      resetTimer.current = null;
    }, 2000);
  }

  return (
    <article className={`interaction interaction--${interaction.kind}`}>
      <p className="interaction__role">{interaction.kind === "user_message" ? "You" : "Harness"}</p>
      <p className="interaction__body">{text}</p>
      <div className={`interaction__actions interaction__actions--${interaction.kind === "user_message" ? "user" : "assistant"}`}>
        <button type="button" className="interaction__copy" aria-label={`Copy ${role} message`} title={copyStatus === "copied" ? "Copied" : "Copy message"} data-copy-state={copyStatus} onClick={() => void copyMessage()}>
          {copyStatus === "copied" ? (
            <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m4 10 4 4 8-8" /></svg>
          ) : (
            <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" aria-hidden="true"><rect x="7" y="6" width="9" height="11" rx="1.5" /><path d="M13 6V4.5A1.5 1.5 0 0 0 11.5 3h-6A1.5 1.5 0 0 0 4 4.5v8A1.5 1.5 0 0 0 5.5 14H7" /></svg>
          )}
        </button>
        <span role="status" className="interaction__copy-announcement">
          {copyStatus === "copying" ? "Copying message" : copyStatus === "copied" ? "Copied to clipboard" : ""}
        </span>
        {copyStatus === "failed" ? <span role="alert" className="interaction__copy-announcement interaction__copy-announcement--error">Could not copy message</span> : null}
      </div>
    </article>
  );
}
