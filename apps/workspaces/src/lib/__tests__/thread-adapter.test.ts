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

async function collect(adapter: ReturnType<typeof createCatalystAdapter>, text = "hello", signal = new AbortController().signal) {
  const opts = { messages: [userMessage(text)], abortSignal: signal } as unknown as ChatModelRunOptions;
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

  test("a drop before turn.started follows the LAST user row's turn in the record", async () => {
    const adapter = createCatalystAdapter({
      path: "/p",
      fetcher: async () => { throw new TypeError("Load failed"); }, // Safari wording: no regex involved
      pollSession: async () => [
        { id: "o1", seq: 1, turn_id: "old", role: "user", kind: "text", content: { text: "earlier" } },
        { id: "o2", seq: 2, turn_id: "old", role: "system", kind: "event", content: { event: "turn.end", status: "completed" } },
        { id: "r1", seq: 3, turn_id: "t5", role: "user", kind: "text", content: { text: "hello" } },
        { id: "r2", seq: 4, turn_id: "t5", role: "assistant", kind: "text", content: { text: "Hi!" } },
        { id: "r3", seq: 5, turn_id: "t5", role: "system", kind: "event", content: { event: "turn.end", status: "completed" } },
      ],
      onMeta: () => {},
      pollIntervalMs: 1,
    });
    const out = await collect(adapter);
    expect(out.at(-1)).toMatchObject({ status: { type: "complete", reason: "stop" }, content: [{ type: "text", text: "Hi!" }] });
  });

  test("poll failures keep the streamed content and surface an error after repeated failures", async () => {
    const yielded: ChatModelRunResult[] = [];
    const adapter = createCatalystAdapter({
      path: "/p",
      fetcher: async () => sse(['event: turn.started\ndata: {"turn_id": "t7"}\n\nevent: text.delta\ndata: {"delta": "kept"}\n\n']),
      pollSession: async () => { throw new Error("401 session expired"); },
      onMeta: () => {},
      pollIntervalMs: 1,
      maxPollFailures: 3,
    });
    for (const r of await collect(adapter)) yielded.push(r);
    const last = yielded.at(-1)!;
    expect(last.content).toEqual([{ type: "text", text: "kept" }]);
    expect(last.status).toMatchObject({ type: "incomplete", reason: "error", error: expect.stringContaining("401 session expired") });
    // once content appeared it never went blank (the record failures did not wipe the stream)
    const firstWithContent = yielded.findIndex((r) => (r.content?.length ?? 0) > 0);
    expect(firstWithContent).toBeGreaterThanOrEqual(0);
    expect(yielded.slice(firstWithContent).every((r) => (r.content?.length ?? 0) > 0)).toBe(true);
  });

  test("Stop (abort) while resuming from the record ends the run as cancelled and stops polling", async () => {
    let polls = 0;
    const controller = new AbortController();
    const adapter = createCatalystAdapter({
      path: "/p",
      fetcher: async () => sse(['event: turn.started\ndata: {"turn_id": "t8"}\n\n']),
      pollSession: async () => { polls += 1; if (polls === 2) controller.abort(); return [{ id: "u", seq: 1, turn_id: "t8", role: "user", kind: "text", content: { text: "hello" } }]; },
      onMeta: () => {},
      pollIntervalMs: 1,
    });
    const out = await collect(adapter, "hello", controller.signal);
    expect(out.at(-1)!.status).toEqual({ type: "incomplete", reason: "cancelled" });
    const after = polls;
    await new Promise((r) => setTimeout(r, 20));
    expect(polls).toBe(after);
  });

  test("the resume loop does not re-yield identical snapshots", async () => {
    let polls = 0;
    const adapter = createCatalystAdapter({
      path: "/p",
      fetcher: async () => sse(['event: turn.started\ndata: {"turn_id": "t9"}\n\n']),
      pollSession: async () => {
        polls += 1;
        const rows = [{ id: "u", seq: 1, turn_id: "t9", role: "user", kind: "text", content: { text: "hello" } },
                      { id: "a", seq: 2, turn_id: "t9", role: "assistant", kind: "text", content: { text: "same" } }];
        return polls < 4 ? rows : [...rows, { id: "e", seq: 3, turn_id: "t9", role: "system", kind: "event", content: { event: "turn.end", status: "completed" } }];
      },
      onMeta: () => {},
      pollIntervalMs: 1,
    });
    const out = await collect(adapter);
    const running = out.filter((r) => r.status?.type === "running" && r.content?.length);
    expect(running.length).toBe(1);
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
