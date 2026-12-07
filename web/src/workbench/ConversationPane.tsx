import { type ReactNode, useRef, useState } from "react";

import type { TimelineInteraction } from "../api/types";
import type { TimelineController } from "../sessions/useTimeline";
import type { CurrentRunController } from "../runs/useCurrentRun";

export function ConversationPane({ timeline, currentRun, settings }: { settings?: ReactNode; timeline: TimelineController; currentRun: CurrentRunController }) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const [message, setMessage] = useState("");

  async function loadOlder() {
    const container = scrollRef.current;
    const priorHeight = container?.scrollHeight ?? 0;
    await timeline.loadOlder();
    requestAnimationFrame(() => {
      if (container) container.scrollTop += container.scrollHeight - priorHeight;
    });
  }

  return (
    <section className="conversation" aria-label="Conversation">
      <div className="conversation__scroll" ref={scrollRef}>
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
          {timeline.interactions.map((interaction) => (
            <Interaction key={`${interaction.sequence_from}-${interaction.sequence_through}`} interaction={interaction} />
          ))}
        </div>
      </div>
      {settings && <div className="conversation__settings">{settings}</div>}
      <form className="composer" onSubmit={(event) => {
        event.preventDefault();
        const submitted = message.trim();
        if (!submitted || currentRun.busy) return;
        setMessage("");
        void currentRun.submit(submitted);
      }}>
        <label htmlFor="message">Message</label>
        <textarea id="message" rows={3} placeholder="Continue this session…" value={message} onChange={(event) => setMessage(event.target.value)} />
        <button type="submit" disabled={currentRun.busy || !message.trim()}>Send</button>
        {currentRun.notice ? <p role="status">{currentRun.notice}</p> : null}
      </form>
    </section>
  );
}

function Interaction({ interaction }: { interaction: TimelineInteraction }) {
  if (interaction.kind === "tool_batch") {
    return (
      <section className="interaction interaction--tools" aria-label="Committed tool batch">
        {interaction.text ? <p>{interaction.text}</p> : null}
        <ul>
          {interaction.tools.map((tool) => (
            <li key={tool.tool_call_id}>
              <strong>{tool.name}</strong> <span>{tool.status}</span>
              {tool.summary ? <p>{tool.summary}</p> : null}
            </li>
          ))}
        </ul>
      </section>
    );
  }
  return (
    <article className={`interaction interaction--${interaction.kind}`}>
      <p className="interaction__role">
        {interaction.kind === "user_message" ? "You" : "Harness"}
      </p>
      <p>{interaction.text}</p>
    </article>
  );
}
