/**
 * Transcript view-model for one agent session (spec fc2ee8af D3/D10).
 *
 * `applyTurnEvent` folds live SSE events into an immutable `TurnState`;
 * `historyToEntries` maps the Postgres record (GET /sessions/{id} messages)
 * onto the same `Entry` shape, so a session renders identically whether it
 * was streamed just now or reopened a week later on a hibernated pod.
 * Every function returns new objects — nothing is mutated in place.
 */

export type ApprovalStatus = "pending" | "allowed" | "denied" | "expired";
export type ArtifactKind = "html" | "svg" | "code" | "markdown";
const ARTIFACT_KINDS: readonly ArtifactKind[] = ["html", "svg", "code", "markdown"];
const artifactKind = (v: unknown): ArtifactKind => (ARTIFACT_KINDS.includes(v as ArtifactKind) ? (v as ArtifactKind) : "code");

export type Entry =
  | { kind: "user"; id: string; text: string }
  | { kind: "assistant"; id: string; text: string; blobRef?: string; truncated?: boolean }
  | { kind: "tool"; id: string; tool: string; args: unknown; result?: unknown; isError?: boolean; done: boolean }
  | {
      kind: "approval"; id: string; tool: string; args: unknown; risk?: Record<string, unknown>; reason?: string;
      status: ApprovalStatus; argsHash?: string; expiresAt?: string; ttlSeconds?: number; decision?: string; message?: string;
    }
  | { kind: "system"; id: string; level: "info" | "error"; text: string }
  | {
      kind: "artifact"; id: string; toolCallId?: string; artifactKind: ArtifactKind; title: string; bytes: number;
      language?: string; content?: string; blobRef?: string;
    }
  | { kind: "turn"; id: string; status: string; error?: string; usage?: Record<string, unknown> };

export interface TurnSummary {
  status: string;
  usage?: Record<string, unknown>;
  error?: string;
}

export interface TurnState {
  entries: Entry[];
  running: boolean;
  waking: boolean;
  turnId: string | null;
  /** Turns seen in this view; the fallback turn id when the server sends none. */
  turnSeq: number;
  /** Monotonic counters per turn so entry ids are stable for React keys. */
  counters: { assistant: number; notice: number };
  thinkingChars: number;
  lastTurn: TurnSummary | null;
}

export function initialTurnState(entries: Entry[] = []): TurnState {
  return { entries, running: false, waking: false, turnId: null, turnSeq: 0, counters: { assistant: 0, notice: 0 }, thinkingChars: 0, lastTurn: null };
}

const str = (v: unknown, fallback = ""): string => (typeof v === "string" ? v : v == null ? fallback : String(v));
const obj = (v: unknown): Record<string, unknown> | undefined =>
  v !== null && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : undefined;

function replaceLast(entries: Entry[], next: Entry): Entry[] {
  return [...entries.slice(0, -1), next];
}

function updateById(entries: Entry[], id: string, kind: Entry["kind"], patch: (e: Entry) => Entry): Entry[] {
  return entries.map((e) => (e.kind === kind && e.id === id ? patch(e) : e));
}

function appendText(state: TurnState, delta: string): TurnState {
  const last = state.entries[state.entries.length - 1];
  if (last && last.kind === "assistant" && !last.blobRef) {
    return { ...state, entries: replaceLast(state.entries, { ...last, text: last.text + delta }) };
  }
  const n = state.counters.assistant + 1;
  return {
    ...state,
    counters: { ...state.counters, assistant: n },
    entries: [...state.entries, { kind: "assistant", id: `${state.turnId ?? "t"}:a${n}`, text: delta }],
  };
}

function appendSystem(state: TurnState, level: "info" | "error", text: string): TurnState {
  const n = state.counters.notice + 1;
  return {
    ...state,
    counters: { ...state.counters, notice: n },
    entries: [...state.entries, { kind: "system", id: `${state.turnId ?? "t"}:n${n}`, level, text }],
  };
}

/** Tool ids are scoped by turn: providers reuse short call ids across turns. */
const toolId = (turnId: string | null, callId: unknown, fallback: string): string =>
  turnId ? `${turnId}:${str(callId, fallback)}` : str(callId, fallback);

function artifactEntry(id: string, c: Record<string, unknown>): Extract<Entry, { kind: "artifact" }> {
  return {
    kind: "artifact", id, toolCallId: c.tool_call_id == null ? undefined : str(c.tool_call_id), artifactKind: artifactKind(c.kind),
    title: str(c.title, "Untitled"), bytes: Number(c.bytes) || 0, language: typeof c.language === "string" && c.language ? c.language : undefined,
    content: typeof c.content === "string" ? c.content : undefined, blobRef: typeof c.blob_ref === "string" && c.blob_ref ? c.blob_ref : undefined,
  };
}

function endTurn(state: TurnState, summary: TurnSummary): TurnState {
  // A turn that ended (completed, error, dropped) cannot still be running tools.
  const entries = state.entries.map((e) =>
    e.kind === "tool" && !e.done ? { ...e, done: true, isError: true, result: `turn ${summary.status} before the tool finished` } : e);
  return { ...state, entries, running: false, waking: false, lastTurn: summary };
}

export function applyTurnEvent(state: TurnState, event: string, data: Record<string, unknown>): TurnState {
  switch (event) {
    case "runtime.waking":
      return { ...state, waking: true, running: true };
    case "turn.started": {
      const turnSeq = state.turnSeq + 1;
      return { ...state, waking: false, running: true, turnSeq, turnId: str(data.turn_id, `turn-${turnSeq}`), counters: { assistant: 0, notice: 0 } };
    }
    case "text.delta":
      return appendText(state, str(data.delta));
    case "thinking.delta":
      return { ...state, thinkingChars: state.thinkingChars + str(data.delta).length };
    case "tool.call":
      return {
        ...state,
        entries: [...state.entries, { kind: "tool", id: toolId(state.turnId, data.tool_call_id, `call-${state.entries.length}`), tool: str(data.tool), args: data.args, done: false }],
      };
    case "tool.result": {
      const id = toolId(state.turnId, data.tool_call_id, `call-${state.entries.length}`);
      const known = state.entries.some((e) => e.kind === "tool" && e.id === id);
      const finished = { result: data.result, isError: Boolean(data.is_error), done: true as const };
      return {
        ...state,
        entries: known
          ? updateById(state.entries, id, "tool", (e) => (e.kind === "tool" ? { ...e, ...finished } : e))
          : [...state.entries, { kind: "tool", id, tool: str(data.tool, "tool"), args: undefined, ...finished }], // a result we never saw announced still surfaces
      };
    }
    case "approval.requested": {
      const id = str(data.approval_id);
      const requested = { tool: str(data.tool), args: data.args, risk: obj(data.risk), reason: data.reason === undefined ? undefined : str(data.reason) };
      const known = state.entries.some((e) => e.kind === "approval" && e.id === id);
      return {
        ...state,
        entries: known
          ? updateById(state.entries, id, "approval", (e) => (e.kind === "approval" ? { ...e, ...requested } : e)) // recorded arrived first
          : [...state.entries, { kind: "approval", id, ...requested, status: "pending" }],
      };
    }
    case "approval.recorded": {
      const id = str(data.approval_id);
      const recorded = { argsHash: str(data.args_hash), expiresAt: str(data.expires_at), ttlSeconds: Number(data.ttl_seconds) || undefined };
      const known = state.entries.some((e) => e.kind === "approval" && e.id === id);
      return {
        ...state,
        entries: known
          ? updateById(state.entries, id, "approval", (e) => (e.kind === "approval" ? { ...e, ...recorded } : e))
          : [...state.entries, { kind: "approval", id, tool: str(data.tool, "tool"), args: undefined, status: "pending", ...recorded }],
      };
    }
    case "approval.resolved": {
      const decision = str(data.decision);
      return {
        ...state,
        entries: updateById(state.entries, str(data.approval_id), "approval", (e) =>
          e.kind === "approval" ? { ...e, status: decision === "allow" ? "allowed" : "denied", decision } : e),
      };
    }
    case "approval.expired":
      return {
        ...state,
        entries: updateById(state.entries, str(data.approval_id), "approval", (e) =>
          e.kind === "approval" ? { ...e, status: "expired", message: str(data.message) } : e),
      };
    case "artifact":
      return { ...state, entries: [...state.entries, artifactEntry(str(data.message_id, str(data.tool_call_id, `artifact-${state.entries.length}`)), data)] };
    case "notice":
      return appendSystem(state, "info", str(data.message));
    case "error":
      return endTurn(appendSystem(state, "error", str(data.message, "unknown error")), { status: "error", error: str(data.message, "unknown error") });
    case "turn.end":
      return endTurn(state, { status: str(data.status, "completed"), usage: obj(data.usage), error: data.error === undefined || data.error === null ? undefined : str(data.error) });
    default:
      return state;
  }
}

/** One row of GET /agents/{id}/sessions/{sid} (compute `AgentMessage`). */
export interface RecordMessage {
  id: string;
  seq: number;
  turn_id?: string | null;
  role: string;
  kind: string;
  content: Record<string, unknown>;
  blob_ref?: string | null;
  usage?: Record<string, unknown> | null;
}

export function historyToEntries(rows: RecordMessage[]): Entry[] {
  return rows.reduce<Entry[]>((entries, row) => {
    const c = row.content ?? {};
    switch (row.kind) {
      case "text": {
        const offloaded = c.blob === true;
        const text = offloaded ? str(c.preview) : str(c.text);
        if (row.role === "user") return [...entries, { kind: "user", id: row.id, text }];
        return [...entries, { kind: "assistant", id: row.id, text, ...(offloaded ? { blobRef: row.blob_ref ?? undefined, truncated: true } : {}) }];
      }
      case "tool_call":
        return [...entries, { kind: "tool", id: toolId(row.turn_id ?? null, c.tool_call_id, row.id), tool: str(c.tool), args: c.args, done: false }];
      case "tool_result": {
        const id = toolId(row.turn_id ?? null, c.tool_call_id, row.id);
        const finished = { result: c.result, isError: Boolean(c.is_error), done: true as const };
        return entries.some((e) => e.kind === "tool" && e.id === id)
          ? updateById(entries, id, "tool", (e) => (e.kind === "tool" ? { ...e, ...finished } : e))
          : [...entries, { kind: "tool", id, tool: str(c.tool, "tool"), args: undefined, ...finished }];
      }
      case "approval": {
        const id = str(c.approval_id, row.id);
        if (c.event === "approval.requested") {
          return [...entries, { kind: "approval", id, tool: str(c.tool), args: c.args, risk: obj(c.risk), reason: c.reason === undefined ? undefined : str(c.reason), status: "pending", argsHash: c.args_hash === undefined ? undefined : str(c.args_hash) }];
        }
        if (c.event !== "approval.resolved" && c.event !== "approval.expired") return entries; // bookkeeping rows are not decisions
        const status: ApprovalStatus = c.event === "approval.expired" ? "expired" : str(c.decision) === "allow" ? "allowed" : "denied";
        return updateById(entries, id, "approval", (e) => (e.kind === "approval" ? { ...e, status, decision: c.decision === undefined ? undefined : str(c.decision) } : e));
      }
      case "event":
        if (c.event === "turn.end") return [...entries, { kind: "turn", id: row.id, status: str(c.status, "completed"), error: c.error == null ? undefined : str(c.error), usage: row.usage ?? undefined }];
        if (c.event === "error") return [...entries, { kind: "system", id: row.id, level: "error", text: str(c.message, "error") }];
        return entries;
      case "artifact":
        return [...entries, artifactEntry(row.id, { ...c, blob_ref: row.blob_ref ?? undefined })];
      default:
        return entries; // compaction rows are not rendered
    }
  }, []);
}
