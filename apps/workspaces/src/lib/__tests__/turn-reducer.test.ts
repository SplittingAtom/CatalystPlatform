import { describe, expect, test } from "vitest";
import { applyTurnEvent, historyToEntries, initialTurnState, type TurnState } from "@/lib/turn-reducer";

function run(events: Array<[string, Record<string, unknown>]>, start: TurnState = initialTurnState()): TurnState {
  return events.reduce((s, [e, d]) => applyTurnEvent(s, e, d), start);
}

describe("applyTurnEvent", () => {
  test("accumulates streamed text into one assistant entry and ends the turn with usage", () => {
    const s = run([
      ["turn.started", { session_id: "s", turn_id: "t1" }],
      ["text.delta", { delta: "Hel" }],
      ["text.delta", { delta: "lo" }],
      ["turn.end", { status: "completed", usage: { tokens_in: 12, tokens_out: 3 } }],
    ]);
    expect(s.running).toBe(false);
    expect(s.entries).toEqual([{ kind: "assistant", id: "t1:a1", text: "Hello" }]);
    expect(s.lastTurn).toEqual({ status: "completed", usage: { tokens_in: 12, tokens_out: 3 }, error: undefined });
  });

  test("never mutates the previous state", () => {
    const a = run([["turn.started", { turn_id: "t" }], ["text.delta", { delta: "x" }]]);
    const b = applyTurnEvent(a, "text.delta", { delta: "y" });
    expect(a.entries[0]).toEqual({ kind: "assistant", id: "t:a1", text: "x" });
    expect(b.entries[0]).toEqual({ kind: "assistant", id: "t:a1", text: "xy" });
  });

  test("renders the waking state until the turn starts, then clears it", () => {
    const waking = run([["runtime.waking", { status: "stopped" }]]);
    expect(waking.waking).toBe(true);
    const started = applyTurnEvent(waking, "turn.started", { turn_id: "t" });
    expect(started.waking).toBe(false);
  });

  test("tool calls pair with their results and text after a tool starts a new entry", () => {
    const s = run([
      ["turn.started", { turn_id: "t" }],
      ["text.delta", { delta: "Let me check." }],
      ["tool.call", { tool_call_id: "c1", tool: "bash", args: { command: "ls" } }],
      ["tool.result", { tool_call_id: "c1", tool: "bash", result: "a.txt", is_error: false }],
      ["text.delta", { delta: "Done." }],
      ["turn.end", { status: "completed", usage: {} }],
    ]);
    expect(s.entries.map((e) => e.kind)).toEqual(["assistant", "tool", "assistant"]);
    expect(s.entries[1]).toMatchObject({ kind: "tool", id: "c1", tool: "bash", args: { command: "ls" }, result: "a.txt", isError: false, done: true });
  });

  test("approvals: requested → pending card (with hash/expiry from approval.recorded) → resolved / expired", () => {
    const pending = run([
      ["turn.started", { turn_id: "t" }],
      ["approval.requested", { approval_id: "ui-1", tool: "write", args: { path: "/x" }, risk: { readOnly: false }, reason: "mode ask-on-write" }],
      ["approval.recorded", { approval_id: "ui-1", args_hash: "abc", expires_at: "2026-10-01T06:00:00+00:00", ttl_seconds: 3600 }],
    ]);
    expect(pending.entries[0]).toMatchObject({ kind: "approval", id: "ui-1", tool: "write", status: "pending", argsHash: "abc", expiresAt: "2026-10-01T06:00:00+00:00" });
    const resolved = applyTurnEvent(pending, "approval.resolved", { approval_id: "ui-1", decision: "deny" });
    expect(resolved.entries[0]).toMatchObject({ status: "denied" });
    const expired = applyTurnEvent(pending, "approval.expired", { approval_id: "ui-1", message: "expired" });
    expect(expired.entries[0]).toMatchObject({ status: "expired" });
    const allowed = applyTurnEvent(pending, "approval.resolved", { approval_id: "ui-1", decision: "allow" });
    expect(allowed.entries[0]).toMatchObject({ status: "allowed" });
  });

  test("notices and errors become system entries; an error ends the turn", () => {
    const s = run([
      ["turn.started", { turn_id: "t" }],
      ["notice", { message: "model switched" }],
      ["error", { message: "stream interrupted" }],
    ]);
    expect(s.entries).toEqual([
      { kind: "system", id: "t:n1", level: "info", text: "model switched" },
      { kind: "system", id: "t:n2", level: "error", text: "stream interrupted" },
    ]);
    expect(s.running).toBe(false);
    expect(s.lastTurn?.status).toBe("error");
  });

  test("thinking deltas are counted but not rendered", () => {
    const s = run([["turn.started", { turn_id: "t" }], ["thinking.delta", { delta: "hmm" }]]);
    expect(s.entries).toEqual([]);
    expect(s.thinkingChars).toBe(3);
  });
});

describe("historyToEntries", () => {
  test("maps record rows (text, tool_call/result, approval, event) onto the same entry shape", () => {
    const rows = [
      { id: "m1", seq: 1, role: "user", kind: "text", content: { text: "hi" } },
      { id: "m2", seq: 2, role: "assistant", kind: "tool_call", content: { tool_call_id: "c1", tool: "bash", args: { command: "ls" } } },
      { id: "m3", seq: 3, role: "tool", kind: "tool_result", content: { tool_call_id: "c1", tool: "bash", result: "x", is_error: false } },
      { id: "m4", seq: 4, role: "system", kind: "approval", content: { event: "approval.requested", approval_id: "ui-1", tool: "write", args: {} } },
      { id: "m5", seq: 5, role: "system", kind: "approval", content: { event: "approval.resolved", approval_id: "ui-1", decision: "allow" } },
      { id: "m6", seq: 6, role: "assistant", kind: "text", content: { text: "done" } },
      { id: "m7", seq: 7, role: "system", kind: "event", content: { event: "turn.end", status: "completed" }, usage: { tokens_in: 1, tokens_out: 2 } },
      { id: "m8", seq: 8, role: "assistant", kind: "text", content: { blob: true, preview: "big…", bytes: 99999 }, blob_ref: "agents-blobs/x" },
    ];
    const entries = historyToEntries(rows);
    expect(entries.map((e) => e.kind)).toEqual(["user", "tool", "approval", "assistant", "turn", "assistant"]);
    expect(entries[1]).toMatchObject({ id: "c1", tool: "bash", result: "x", done: true });
    expect(entries[2]).toMatchObject({ id: "ui-1", status: "allowed" });
    expect(entries[4]).toMatchObject({ kind: "turn", status: "completed", usage: { tokens_in: 1, tokens_out: 2 } });
    expect(entries[5]).toMatchObject({ kind: "assistant", text: "big…", blobRef: "agents-blobs/x", truncated: true });
  });
});
