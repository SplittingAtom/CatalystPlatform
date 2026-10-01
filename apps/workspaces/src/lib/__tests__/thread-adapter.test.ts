import { describe, expect, test } from "vitest";
import { createCatalystAdapter, type TurnMeta } from "@/lib/thread-adapter";
import type { ChatModelRunOptions, ChatModelRunResult } from "@assistant-ui/react";

function sse(frames: string[]): Response {
  const enc = new TextEncoder();
  return new Response(new ReadableStream<Uint8Array>({
    start(c) { frames.forEach((f) => c.enqueue(enc.encode(f))); c.close(); },
  }), { status: 200, headers: { "content-type": "text/event-stream" } });
}

const userMessage = (text: string) => ({ role: "user", content: [{ type: "text", text }] });

async function collect(adapter: ReturnType<typeof createCatalystAdapter>, text = "hello") {
  const opts = { messages: [userMessage(text)], abortSignal: new AbortController().signal } as unknown as ChatModelRunOptions;
  const out: ChatModelRunResult[] = [];
  for await (const r of adapter.run(opts) as AsyncGenerator<ChatModelRunResult>) out.push(r);
  return out;
}

describe("createCatalystAdapter", () => {
  test("streams cumulative content and completes with usage metadata; meta reports waking then settled", async () => {
    const metas: TurnMeta[] = [];
    const posted: string[] = [];
    const adapter = createCatalystAdapter({
      path: "/agents/a/sessions/s/turns",
      fetcher: async (_p, init) => { posted.push(String(init?.body)); return sse([
        'event: runtime.waking\ndata: {"status": "stopped"}\n\n',
        'event: turn.started\ndata: {"turn_id": "t1"}\n\nevent: text.delta\ndata: {"delta": "Hel"}\n\n',
        'event: text.delta\ndata: {"delta": "lo"}\n\nevent: tool.call\ndata: {"tool_call_id": "c1", "tool": "bash", "args": {"command": "ls"}}\n\n',
        'event: tool.result\ndata: {"tool_call_id": "c1", "tool": "bash", "result": "a.txt", "is_error": false}\n\n',
        'event: turn.end\ndata: {"status": "completed", "usage": {"tokens_in": 5, "tokens_out": 2}}\n\n',
      ]); },
      pollSession: async () => [],
      onMeta: (m) => metas.push(m),
    });
    const out = await collect(adapter);
    expect(JSON.parse(posted[0])).toEqual({ message: "hello" });
    expect(out.at(-1)).toMatchObject({
      status: { type: "complete", reason: "stop" },
      content: [{ type: "text", text: "Hello" }, { type: "tool-call", toolCallId: "t1:c1", toolName: "bash", result: "a.txt" }],
      metadata: { custom: { usage: { tokens_in: 5, tokens_out: 2 }, turn_id: "t1" } },
    });
    expect(metas.some((m) => m.waking)).toBe(true);
    expect(metas.at(-1)).toMatchObject({ waking: false, running: false, lastTurn: { status: "completed" } });
    // running status while streaming
    expect(out[0].status).toEqual({ type: "running" });
  });

  test("a dropped stream resumes from the record (polled by turn id) without duplicating text", async () => {
    let polls = 0;
    const adapter = createCatalystAdapter({
      path: "/p",
      fetcher: async () => sse(['event: turn.started\ndata: {"turn_id": "t9"}\n\nevent: text.delta\ndata: {"delta": "Hel"}\n\n']),
      pollSession: async () => {
        polls += 1;
        const base = [
          { id: "r1", seq: 1, turn_id: "t9", role: "user", kind: "text", content: { text: "hello" } },
          { id: "r2", seq: 2, turn_id: "t9", role: "assistant", kind: "text", content: { text: "Hello there" } },
        ];
        return polls < 2 ? base : [...base, { id: "r3", seq: 3, turn_id: "t9", role: "system", kind: "event", content: { event: "turn.end", status: "completed" }, usage: { tokens_in: 1, tokens_out: 1 } }];
      },
      onMeta: () => {},
      pollIntervalMs: 1,
    });
    const out = await collect(adapter);
    const last = out.at(-1)!;
    expect(last.status).toEqual({ type: "complete", reason: "stop" });
    expect(last.content).toEqual([{ type: "text", text: "Hello there" }]);
    expect(polls).toBeGreaterThanOrEqual(2);
  });

  test("a non-200 reply ends the run as incomplete with the server detail", async () => {
    const adapter = createCatalystAdapter({
      path: "/p",
      fetcher: async () => new Response(JSON.stringify({ detail: "a turn is already running on this session" }), { status: 409 }),
      pollSession: async () => [],
      onMeta: () => {},
    });
    const out = await collect(adapter);
    expect(out.at(-1)).toMatchObject({ status: { type: "incomplete", reason: "error", error: "a turn is already running on this session" } });
  });
});
