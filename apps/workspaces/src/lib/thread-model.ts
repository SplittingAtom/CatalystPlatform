/**
 * Maps the transcript model (`Entry`, from live events or the record) onto
 * assistant-ui message parts (spec fc2ee8af D10).
 *
 * Approvals travel as tool-call parts named `APPROVAL_TOOL` so the Thread
 * renders them with a dedicated card (allow / deny / remember); their args
 * carry everything the card needs to answer `POST /responses` (approval id,
 * args hash, expiry). Pure functions, new objects only.
 */

import type { ThreadMessageLike } from "@assistant-ui/react";
import type { ReadonlyJSONObject } from "assistant-stream/utils";
import { historyToEntries, type Entry, type RecordMessage } from "./turn-reducer";

export const APPROVAL_TOOL = "catalyst.approval";
/** Artifact chips in the thread; the body lives in the panel, never in the message. */
export const ARTIFACT_PART = "catalyst.artifact";

export type TextPart = { type: "text"; text: string };
export type ToolCallPart = {
  type: "tool-call"; toolCallId: string; toolName: string; args: ReadonlyJSONObject; argsText: string;
  result?: unknown; isError?: boolean;
};
export type AssistantPart = TextPart | ToolCallPart;

export interface ApprovalArgs extends Record<string, unknown> {
  approval_id: string;
  tool: string;
  args: unknown;
  status: string;
  args_hash?: string;
  expires_at?: string;
  ttl_seconds?: number;
  reason?: string;
  risk?: Record<string, unknown>;
  decision?: string;
  message?: string;
}

/** A JSON-safe object for assistant-ui (`undefined` dropped, non-objects wrapped). */
const asObject = (v: unknown): ReadonlyJSONObject => {
  const plain = v !== null && typeof v === "object" && !Array.isArray(v) ? v : { value: v ?? null };
  try {
    return JSON.parse(JSON.stringify(plain)) as ReadonlyJSONObject;
  } catch {
    return { value: String(v) };
  }
};

const argsText = (v: unknown): string => {
  try {
    return JSON.stringify(v ?? null) ?? "null";
  } catch {
    return String(v);
  }
};

export function approvalArgs(e: Extract<Entry, { kind: "approval" }>): ApprovalArgs {
  return {
    approval_id: e.id, tool: e.tool, args: e.args, status: e.status, args_hash: e.argsHash, expires_at: e.expiresAt,
    ttl_seconds: e.ttlSeconds, reason: e.reason, risk: e.risk, decision: e.decision, message: e.message,
  };
}

/** The assistant-side parts of a transcript slice (user/turn entries are carried elsewhere). */
export function entriesToParts(entries: readonly Entry[]): AssistantPart[] {
  return entries.flatMap<AssistantPart>((e) => {
    switch (e.kind) {
      case "assistant":
        return e.text ? [{ type: "text", text: e.text }] : [];
      case "tool":
        return [{
          type: "tool-call", toolCallId: e.id, toolName: e.tool, args: asObject(e.args), argsText: argsText(e.args),
          ...(e.done ? { result: e.result, isError: Boolean(e.isError) } : {}),
        }];
      case "approval": {
        const args = approvalArgs(e);
        return [{ type: "tool-call", toolCallId: e.id, toolName: APPROVAL_TOOL, args: asObject(args), argsText: argsText(args) }];
      }
      case "artifact": {
        const args = { message_id: e.id, kind: e.artifactKind, title: e.title, bytes: e.bytes, language: e.language ?? null };
        return [{ type: "tool-call", toolCallId: e.id, toolName: ARTIFACT_PART, args, argsText: argsText(args) }];
      }
      case "system":
        return [{ type: "text", text: `${e.level === "error" ? "⚠︎" : "ℹ︎"} ${e.text}` }];
      default:
        return [];
    }
  });
}

type TurnStatus = NonNullable<ThreadMessageLike["status"]>;

export const OPEN_TURN_NOTE = "this turn was still running when the session was opened; its outcome lands in the record";

function turnStatus(turn: Extract<Entry, { kind: "turn" }> | undefined): TurnStatus {
  if (!turn) return { type: "incomplete", reason: "other", error: OPEN_TURN_NOTE };
  if (turn.status === "completed") return { type: "complete", reason: "stop" };
  return { type: "incomplete", reason: turn.status === "timeout" ? "length" : "error", error: turn.error ?? turn.status };
}

/**
 * The record (GET /sessions/{id}) as assistant-ui thread messages: each user
 * row starts a user message; everything until the next user row is one
 * assistant message whose status/usage come from the turn.end row.
 */
export function recordToThreadMessages(rows: readonly RecordMessage[]): ThreadMessageLike[] {
  const entries = historyToEntries([...rows]);
  const turnIdByEntry = new Map<string, string | undefined>(rows.map((r) => [r.id, r.turn_id ?? undefined]));
  const out: ThreadMessageLike[] = [];
  let pending: Entry[] = [];
  let pendingTurn: string | undefined;

  const flush = () => {
    if (!pendingTurn && pending.length === 0) return;
    const turn = pending.find((e): e is Extract<Entry, { kind: "turn" }> => e.kind === "turn");
    const usage = turn?.usage;
    out.push({
      role: "assistant",
      id: pendingTurn ?? `assistant-${out.length}`,
      content: entriesToParts(pending),
      status: turnStatus(turn),
      metadata: { custom: { ...(usage ? { usage } : {}), turn_id: pendingTurn } },
    });
    pending = [];
    pendingTurn = undefined;
  };

  for (const e of entries) {
    if (e.kind === "user") {
      flush();
      out.push({ role: "user", id: e.id, content: [{ type: "text", text: e.text }] });
      pendingTurn = turnIdByEntry.get(e.id);
      continue;
    }
    pending = [...pending, e];
    if (!pendingTurn) pendingTurn = turnIdByEntry.get(e.id);
  }
  flush();
  return out;
}
