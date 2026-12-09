export const RUN_STATUSES = [
  "created",
  "running",
  "waiting_approval",
  "completed",
  "failed",
  "cancelled",
] as const;

export type RunStatus = (typeof RUN_STATUSES)[number];

export type SessionView = {
  session_id: string;
  profile_id: string;
  title: string | null;
  created_at: string;
  updated_at: string;
  archived: boolean;
  workspace_id: string | null;
  pinned: boolean;
};

export type TaskView = {
  session_id: string;
  run_id: string;
  submission_id: string;
  status: RunStatus;
};

export type ArtifactView = {
  artifact_id: string;
  media_type: string;
  size_bytes: number;
  sha256: string;
  name: string | null;
};

export type ToolCallView = {
  tool_call_id: string;
  name: string;
  approval_scope: string;
  workspace_id: string;
  approval_preview: Record<string, string> | null;
  requires_approval: boolean;
  approved: boolean | null;
  settled: boolean;
};

export type RunView = {
  run_id: string;
  session_id: string;
  submission_id: string;
  status: RunStatus;
  terminal: boolean;
  journal_version: number;
  journal_sequence: number;
  pending_tool_call_id: string | null;
  tool_calls: ToolCallView[];
  final_text: string | null;
  final_artifacts: ArtifactView[];
  truncated: boolean;
  failure: { code: string; message: string } | null;
};

export type TimelineTool = {
  tool_call_id: string;
  name: string;
  status: "succeeded" | "denied" | "failed";
  summary: string | null;
  artifact_ids: string[];
};

export type TimelineInteraction =
  | {
      sequence_from: number;
      sequence_through: number;
      kind: "user_message" | "assistant_message";
      text: string;
    }
  | {
      sequence_from: number;
      sequence_through: number;
      kind: "tool_batch";
      text: string | null;
      tools: TimelineTool[];
    };

export type TimelinePage = {
  interactions: TimelineInteraction[];
  next_before_sequence: number | null;
};

export type RunEvent = {
  event_id: number;
  kind: string;
  session_id: string;
  run_id: string;
  status: string;
  journal_version: number;
  journal_sequence: number;
  created_at: string;
};

export function decodeSessionsResponse(value: unknown): SessionView[] {
  const root = record(value, ["sessions"]);
  if (!Array.isArray(root.sessions)) invalid();
  return root.sessions.map(decodeSessionView);
}

export function decodeSessionView(value: unknown): SessionView {
  const source = record(value, ["created_at", "profile_id", "session_id", "title", "updated_at", "workspace_id", "pinned"]);
  return {
    session_id: text(source.session_id),
    profile_id: text(source.profile_id),
    title: nullableText(source.title),
    created_at: timestamp(source.created_at),
    updated_at: timestamp(source.updated_at),
    archived: false,
    workspace_id: nullableText(source.workspace_id),
    pinned: boolean(source.pinned),
  };
}

export function decodeTasksResponse(value: unknown): { tasks: TaskView[]; next_cursor: string | null } {
  const root = record(value, ["next_cursor", "tasks"]);
  if (!Array.isArray(root.tasks)) invalid();
  return {
    tasks: root.tasks.map((item) => {
      const source = record(item, ["run_id", "session_id", "status", "submission_id"]);
      return {
        session_id: text(source.session_id),
        run_id: text(source.run_id),
        submission_id: text(source.submission_id),
        status: runStatus(source.status),
      };
    }),
    next_cursor: nullableText(root.next_cursor),
  };
}

export function decodeRunView(value: unknown): RunView | null {
  if (value === null) return null;
  const source = record(value, [
    "failure",
    "final_artifacts",
    "final_text",
    "journal_sequence",
    "journal_version",
    "pending_tool_call_id",
    "run_id",
    "session_id",
    "status",
    "submission_id",
    "terminal",
    "tool_calls",
    "truncated",
  ]);
  if (!Array.isArray(source.tool_calls) || !Array.isArray(source.final_artifacts)) invalid();
  return {
    run_id: text(source.run_id),
    session_id: text(source.session_id),
    submission_id: text(source.submission_id),
    status: runStatus(source.status),
    terminal: boolean(source.terminal),
    journal_version: integer(source.journal_version, 0),
    journal_sequence: integer(source.journal_sequence, 0),
    pending_tool_call_id: nullableText(source.pending_tool_call_id),
    tool_calls: source.tool_calls.map(decodeToolCall),
    final_text: nullableText(source.final_text),
    final_artifacts: source.final_artifacts.map(decodeArtifact),
    truncated: boolean(source.truncated),
    failure: decodeFailure(source.failure),
  };
}

export function decodeTimelinePage(value: unknown): TimelinePage {
  const root = record(value, ["interactions", "next_before_sequence"]);
  if (!Array.isArray(root.interactions)) invalid();
  return {
    interactions: root.interactions.map(decodeTimelineInteraction),
    next_before_sequence:
      root.next_before_sequence === null ? null : integer(root.next_before_sequence, 1),
  };
}

export function decodeRunEvent(value: unknown): RunEvent {
  const source = record(value, [
    "created_at",
    "event_id",
    "journal_sequence",
    "journal_version",
    "kind",
    "run_id",
    "session_id",
    "status",
  ]);
  return {
    event_id: integer(source.event_id, 1),
    kind: text(source.kind),
    session_id: text(source.session_id),
    run_id: text(source.run_id),
    status: text(source.status),
    journal_version: integer(source.journal_version, 0),
    journal_sequence: integer(source.journal_sequence, 0),
    created_at: timestamp(source.created_at),
  };
}

function decodeTimelineInteraction(value: unknown): TimelineInteraction {
  if (!isRecord(value) || typeof value.kind !== "string") invalid();
  if (value.kind === "user_message" || value.kind === "assistant_message") {
    const source = record(value, ["kind", "sequence_from", "sequence_through", "text"]);
    return {
      sequence_from: integer(source.sequence_from, 1),
      sequence_through: integer(source.sequence_through, 1),
      kind: value.kind,
      text: text(source.text, true),
    };
  }
  if (value.kind !== "tool_batch") invalid();
  const source = record(value, ["kind", "sequence_from", "sequence_through", "text", "tools"]);
  if (!Array.isArray(source.tools)) invalid();
  return {
    sequence_from: integer(source.sequence_from, 1),
    sequence_through: integer(source.sequence_through, 1),
    kind: "tool_batch",
    text: nullableText(source.text),
    tools: source.tools.map((tool) => {
      const item = record(tool, ["artifact_ids", "name", "status", "summary", "tool_call_id"]);
      if (
        !Array.isArray(item.artifact_ids) ||
        !["succeeded", "denied", "failed"].includes(String(item.status))
      ) {
        invalid();
      }
      return {
        tool_call_id: text(item.tool_call_id),
        name: text(item.name),
        status: item.status as TimelineTool["status"],
        summary: nullableText(item.summary),
        artifact_ids: item.artifact_ids.map((id) => text(id)),
      };
    }),
  };
}

function decodeToolCall(value: unknown): ToolCallView {
  const source = record(value, [
    "approval_preview",
    "approval_scope",
    "approved",
    "name",
    "requires_approval",
    "settled",
    "tool_call_id",
    "workspace_id",
  ]);
  return {
    tool_call_id: text(source.tool_call_id),
    name: text(source.name),
    approval_scope: text(source.approval_scope),
    workspace_id: text(source.workspace_id),
    approval_preview: stringRecordOrNull(source.approval_preview),
    requires_approval: boolean(source.requires_approval),
    approved: nullableBoolean(source.approved),
    settled: boolean(source.settled),
  };
}

function decodeArtifact(value: unknown): ArtifactView {
  const source = record(value, ["artifact_id", "media_type", "name", "sha256", "size_bytes"]);
  return {
    artifact_id: text(source.artifact_id),
    media_type: text(source.media_type),
    size_bytes: integer(source.size_bytes, 0),
    sha256: text(source.sha256),
    name: nullableText(source.name),
  };
}

function decodeFailure(value: unknown): RunView["failure"] {
  if (value === null) return null;
  const source = record(value, ["code", "message"]);
  return { code: text(source.code), message: text(source.message) };
}

function record(value: unknown, keys: string[]): Record<string, unknown> {
  if (!isRecord(value) || Object.keys(value).sort().join(",") !== [...keys].sort().join(",")) invalid();
  return value;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function text(value: unknown, allowEmpty = false): string {
  if (typeof value !== "string" || (!allowEmpty && value.length === 0) || value.length > 1_048_576) {
    invalid();
  }
  return value;
}

function nullableText(value: unknown): string | null {
  return value === null ? null : text(value, true);
}

function timestamp(value: unknown): string {
  const result = text(value);
  if (!Number.isFinite(Date.parse(result))) invalid();
  return result;
}

function integer(value: unknown, minimum: number): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < minimum) invalid();
  return value;
}

function boolean(value: unknown): boolean {
  if (typeof value !== "boolean") invalid();
  return value;
}

function nullableBoolean(value: unknown): boolean | null {
  return value === null ? null : boolean(value);
}

function runStatus(value: unknown): RunStatus {
  if (typeof value !== "string" || !(RUN_STATUSES as readonly string[]).includes(value)) invalid();
  return value as RunStatus;
}

function stringRecordOrNull(value: unknown): Record<string, string> | null {
  if (value === null) return null;
  if (!isRecord(value) || Object.values(value).some((item) => typeof item !== "string")) invalid();
  return value as Record<string, string>;
}

function invalid(): never {
  throw new Error("invalid local service response");
}
