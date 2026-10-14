import { describe, expect, test } from "vitest";
import { APPROVAL_TOOL, ARTIFACT_PART, entriesToParts, recordToThreadMessages } from "@/lib/thread-model";
import type { Entry } from "@/lib/turn-reducer";

describe("entriesToParts", () => {
  test("text, tool and approval entries become assistant-ui parts; user/turn/system entries do not", () => {
    const entries: Entry[] = [
      { kind: "user", id: "u", text: "hi" },
      { kind: "assistant", id: "a1", text: "Let me look." },
      { kind: "tool", id: "t:c1", tool: "bash", args: { command: "ls" }, result: "a.txt", isError: false, done: true },
      { kind: "approval", id: "ui-1", tool: "write", args: { path: "/x" }, status: "pending", argsHash: "h", expiresAt: "2026-10-01T06:00:00Z", reason: "mode ask-on-write", risk: { readOnly: false } },
      { kind: "system", id: "n1", level: "info", text: "model switched" },
      { kind: "assistant", id: "a2", text: "Done." },
      { kind: "turn", id: "e", status: "completed", usage: { tokens_in: 1, tokens_out: 2 } },
    ];
    const parts = entriesToParts(entries);
    expect(parts).toEqual([
      { type: "text", text: "Let me look." },
      { type: "tool-call", toolCallId: "t:c1", toolName: "bash", args: { command: "ls" }, argsText: '{"command":"ls"}', result: "a.txt", isError: false },
      { type: "tool-call", toolCallId: "ui-1", toolName: APPROVAL_TOOL, argsText: expect.any(String),
        args: { approval_id: "ui-1", tool: "write", args: { path: "/x" }, status: "pending", args_hash: "h", expires_at: "2026-10-01T06:00:00Z", reason: "mode ask-on-write", risk: { readOnly: false } } },
      { type: "text", text: "ℹ︎ model switched" },
      { type: "text", text: "Done." },
    ]);
  });

  test("artifacts become chip tool-call parts (no body in the thread)", () => {
    const parts = entriesToParts([{ kind: "artifact", id: "m-1", toolCallId: "c9", artifactKind: "html", title: "Chart", bytes: 27, language: undefined, content: "<html>secret</html>", blobRef: "r" }]);
    expect(parts).toEqual([{ type: "tool-call", toolCallId: "m-1", toolName: ARTIFACT_PART, args: { message_id: "m-1", kind: "html", title: "Chart", bytes: 27, language: null }, argsText: expect.any(String) }]);
    expect(JSON.stringify(parts)).not.toContain("secret");
  });

  test("a running tool has no result and a non-object args still stringifies", () => {
    const parts = entriesToParts([{ kind: "tool", id: "c", tool: "read", args: "raw", done: false }]);
    expect(parts).toEqual([{ type: "tool-call", toolCallId: "c", toolName: "read", args: { value: "raw" }, argsText: '"raw"' }]);
  });
});

describe("recordToThreadMessages", () => {
  test("groups record rows into user / assistant thread messages with status and usage", () => {
    const rows = [
      { id: "m1", seq: 1, turn_id: "t1", role: "user", kind: "text", content: { text: "hi" } },
      { id: "m2", seq: 2, turn_id: "t1", role: "assistant", kind: "tool_call", content: { tool_call_id: "c1", tool: "bash", args: { command: "ls" } } },
      { id: "m3", seq: 3, turn_id: "t1", role: "tool", kind: "tool_result", content: { tool_call_id: "c1", tool: "bash", result: "x", is_error: false } },
      { id: "m4", seq: 4, turn_id: "t1", role: "assistant", kind: "text", content: { text: "done" } },
      { id: "m5", seq: 5, turn_id: "t1", role: "system", kind: "event", content: { event: "turn.end", status: "completed" }, usage: { tokens_in: 10, tokens_out: 2 } },
      { id: "m6", seq: 6, turn_id: "t2", role: "user", kind: "text", content: { text: "again" } },
      { id: "m7", seq: 7, turn_id: "t2", role: "system", kind: "event", content: { event: "turn.end", status: "expired", error: "an approval expired" } },
      { id: "m8", seq: 8, turn_id: "t3", role: "user", kind: "text", content: { text: "third" } },
      { id: "m9", seq: 9, turn_id: "t3", role: "assistant", kind: "text", content: { text: "partial" } },
    ];
    const msgs = recordToThreadMessages(rows);
    expect(msgs.map((m) => m.role)).toEqual(["user", "assistant", "user", "assistant", "user", "assistant"]);
    expect(msgs[0]).toMatchObject({ id: "m1", content: [{ type: "text", text: "hi" }] });
    expect(msgs[1]).toMatchObject({
      id: "t1", status: { type: "complete", reason: "stop" }, metadata: { custom: { usage: { tokens_in: 10, tokens_out: 2 }, turn_id: "t1" } },
      content: [{ type: "tool-call", toolCallId: "t1:c1", toolName: "bash", result: "x" }, { type: "text", text: "done" }],
    });
    expect(msgs[3]).toMatchObject({ status: { type: "incomplete", reason: "error", error: "an approval expired" }, content: [] });
    // a turn still open in the record (no turn.end row) is flagged, never shown as a clean completion
    expect(msgs[5]).toMatchObject({ status: { type: "incomplete", reason: "other", error: expect.stringContaining("still running") }, content: [{ type: "text", text: "partial" }] });
  });

  test("empty record → no messages", () => {
    expect(recordToThreadMessages([])).toEqual([]);
  });
});
