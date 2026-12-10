import { useLayoutEffect, useRef, useState } from "react";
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
  if (interaction.kind === "tool_batch") {
    return <ToolBatch interaction={interaction} />;
  }
  const role = interaction.kind === "user_message" ? "user" : "Harness";
  const text = interaction.text;

  async function copyMessage() {
    const requestId = ++copyRequestId.current;
    setCopyStatus("copying");
    try {
      const copied = await window.harnessDesktop?.copyText(text);
      if (requestId === copyRequestId.current) setCopyStatus(copied ? "copied" : "failed");
    } catch {
      if (requestId === copyRequestId.current) setCopyStatus("failed");
    }
  }

  return (
    <article className={`interaction interaction--${interaction.kind}`}>
      <div className="interaction__header">
        <p className="interaction__role">{interaction.kind === "user_message" ? "You" : "Harness"}</p>
        <button type="button" className="interaction__copy" aria-label={`Copy ${role} message`} onClick={() => void copyMessage()}>Copy</button>
      </div>
      <p>{interaction.text}</p>
      {copyStatus !== "idle" ? (
        <p role={copyStatus === "failed" ? "alert" : "status"} className="interaction__copy-status">
          {copyStatus === "copying" ? "Copying message" : copyStatus === "copied" ? "Copied to clipboard" : "Could not copy message"}
        </p>
      ) : null}
    </article>
  );
}
