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
    expect(s.entries[1]).toMatchObject({ kind: "tool", id: "t:c1", tool: "bash", args: { command: "ls" }, result: "a.txt", isError: false, done: true });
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

  test("entry ids stay unique across turns even when turn.started carries no turn_id", () => {
    const one = run([["turn.started", {}], ["text.delta", { delta: "a" }], ["turn.end", { status: "completed" }]]);
    const two = run([["turn.started", {}], ["text.delta", { delta: "b" }]], one);
    const ids = two.entries.map((e) => e.id);
    expect(new Set(ids).size).toBe(ids.length);
  });

  test("tool ids are scoped by turn, an orphan result still surfaces, and turn end closes open tools", () => {
    const first = run([
      ["turn.started", { turn_id: "t1" }],
      ["tool.call", { tool_call_id: "c1", tool: "bash", args: {} }],
      ["tool.result", { tool_call_id: "c1", result: "one", is_error: false }],
      ["turn.end", { status: "completed" }],
    ]);
    const second = run([
      ["turn.started", { turn_id: "t2" }],
      ["tool.call", { tool_call_id: "c1", tool: "bash", args: {} }],   // same provider id, new turn
      ["tool.result", { tool_call_id: "zzz", tool: "write", result: "late", is_error: true }], // never announced
      ["tool.call", { tool_call_id: "c2", tool: "read", args: {} }],
      ["error", { message: "stream interrupted" }],
    ], first);
    const tools = second.entries.filter((e) => e.kind === "tool");
    expect(tools.map((e) => e.id)).toEqual(["t1:c1", "t2:c1", "t2:zzz", "t2:c2"]);
    expect(tools[0]).toMatchObject({ result: "one", done: true });
    expect(tools[2]).toMatchObject({ tool: "write", result: "late", isError: true, done: true });
    // the turn ended (error) while t2:c1 / t2:c2 were running: they are closed, not left spinning
    expect(tools[1]).toMatchObject({ done: true, isError: true, result: "turn error before the tool finished" });
    expect(tools[3]).toMatchObject({ done: true, isError: true });
  });

  test("approval.recorded arriving before approval.requested still yields one pending card", () => {
    const s = run([
      ["turn.started", { turn_id: "t" }],
      ["approval.recorded", { approval_id: "ui-1", tool: "write", args_hash: "h", expires_at: "x", ttl_seconds: 5 }],
      ["approval.requested", { approval_id: "ui-1", tool: "write", args: { path: "/x" } }],
    ]);
    const cards = s.entries.filter((e) => e.kind === "approval");
    expect(cards).toHaveLength(1);
    expect(cards[0]).toMatchObject({ id: "ui-1", status: "pending", argsHash: "h", args: { path: "/x" } });
  });

  test("thinking deltas are counted but not rendered", () => {
    const s = run([["turn.started", { turn_id: "t" }], ["thinking.delta", { delta: "hmm" }]]);
    expect(s.entries).toEqual([]);
    expect(s.thinkingChars).toBe(3);
  });
});

describe("artifacts", () => {
  test("a live artifact event becomes an artifact entry carrying its body and record ids", () => {
    const s = run([
      ["turn.started", { turn_id: "t" }],
      ["artifact", { tool_call_id: "c9", kind: "html", title: "Chart", bytes: 27, language: null, content: "<html>x</html>", message_id: "m-1", blob_ref: "agents-artifacts/s/m-1.html" }],
    ]);
    expect(s.entries).toEqual([{ kind: "artifact", id: "m-1", toolCallId: "c9", artifactKind: "html", title: "Chart", bytes: 27, language: undefined, content: "<html>x</html>", blobRef: "agents-artifacts/s/m-1.html" }]);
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
      { id: "m9", seq: 9, role: "system", kind: "approval", content: { event: "approval.recorded", approval_id: "ui-1", args_hash: "h" } }, // not a decision
      { id: "m10", seq: 10, role: "tool", kind: "tool_result", content: { tool_call_id: "orphan", tool: "read", result: "r" } },
      { id: "m11", seq: 11, role: "assistant", kind: "artifact", content: { tool_call_id: "c9", kind: "code", title: "query.sql", bytes: 8, language: "sql" }, blob_ref: "agents-artifacts/s/m11.txt" },
      { id: "m12", seq: 12, role: "assistant", kind: "artifact", content: { tool_call_id: "c10", kind: "svg", title: "Logo", bytes: 6, language: null, content: "<svg/>" }, blob_ref: null },
    ];
    const entries = historyToEntries(rows);
    expect(entries.map((e) => e.kind)).toEqual(["user", "tool", "approval", "assistant", "turn", "assistant", "tool", "artifact", "artifact"]);
    expect(entries[7]).toEqual({ kind: "artifact", id: "m11", toolCallId: "c9", artifactKind: "code", title: "query.sql", bytes: 8, language: "sql", content: undefined, blobRef: "agents-artifacts/s/m11.txt" });
    expect(entries[8]).toMatchObject({ id: "m12", artifactKind: "svg", content: "<svg/>", blobRef: undefined });
    expect(entries[6]).toMatchObject({ id: "orphan", tool: "read", result: "r", done: true });
    expect(entries[1]).toMatchObject({ id: "c1", tool: "bash", result: "x", done: true });
    expect(entries[2]).toMatchObject({ id: "ui-1", status: "allowed" });
    expect(entries[4]).toMatchObject({ kind: "turn", status: "completed", usage: { tokens_in: 1, tokens_out: 2 } });
    expect(entries[5]).toMatchObject({ kind: "assistant", text: "big…", blobRef: "agents-blobs/x", truncated: true });
  });
});
