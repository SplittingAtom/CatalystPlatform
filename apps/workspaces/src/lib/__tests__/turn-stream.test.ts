import { describe, expect, test } from "vitest";
import { runTurn } from "@/lib/turn-stream";

function sseResponse(frames: string[], status = 200): Response {
  const enc = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      frames.forEach((f) => controller.enqueue(enc.encode(f)));
      controller.close();
    },
  });
  return new Response(body, { status, headers: { "content-type": status === 200 ? "text/event-stream" : "application/json" } });
}

describe("runTurn", () => {
  test("POSTs the message and dispatches every parsed event, then resolves with the end summary", async () => {
    const seen: Array<[string, Record<string, unknown>]> = [];
    const calls: Array<{ path: string; init?: RequestInit }> = [];
    const fetcher = async (path: string, init?: RequestInit) => {
      calls.push({ path, init });
      return sseResponse([
        'event: turn.started\ndata: {"turn_id": "t"}\n\nevent: text.de',
        'lta\ndata: {"delta": "hi"}\n\n: keepalive\n\n',
        'event: turn.end\ndata: {"status": "completed", "usage": {"tokens_in": 1, "tokens_out": 1}}\n\n',
      ]);
    };
    const end = await runTurn({ fetcher, path: "/agents/a/sessions/s/turns", message: "hello", onEvent: (e, d) => seen.push([e, d]) });
    expect(calls[0].path).toBe("/agents/a/sessions/s/turns");
    expect(JSON.parse(String(calls[0].init?.body))).toEqual({ message: "hello" });
    expect(seen.map(([e]) => e)).toEqual(["turn.started", "text.delta", "turn.end"]);
    expect(end).toEqual({ status: "completed", usage: { tokens_in: 1, tokens_out: 1 }, error: undefined });
  });

  test("a non-200 response becomes a synthetic error event with the server detail", async () => {
    const seen: string[] = [];
    const fetcher = async () => new Response(JSON.stringify({ detail: "a turn is already running on this session" }), { status: 409 });
    const end = await runTurn({ fetcher, path: "/p", message: "x", onEvent: (e, d) => seen.push(`${e}:${d.message}`) });
    expect(seen).toEqual(["error:a turn is already running on this session"]);
    expect(end.status).toBe("error");
  });

  test("a stream that ends without turn.end reports a TRANSPORT error (the turn may still be alive)", async () => {
    const seen: Array<[string, Record<string, unknown>]> = [];
    const fetcher = async () => sseResponse(['event: turn.started\ndata: {"turn_id": "t"}\n\nevent: text.delta\ndata: {"delta": "par"}\n\n']);
    const end = await runTurn({ fetcher, path: "/p", message: "x", onEvent: (e, d) => seen.push([e, d]) });
    expect(seen.map(([e]) => e)).toEqual(["turn.started", "text.delta", "error"]);
    expect(seen[2][1]).toMatchObject({ transport: true });
    expect(end).toMatchObject({ status: "error", transport: true, error: expect.stringContaining("ended before turn.end") });
  });

  test("a server-sent error event is NOT a transport error", async () => {
    const seen: Array<[string, Record<string, unknown>]> = [];
    const fetcher = async () => sseResponse(['event: turn.started\ndata: {"turn_id": "t"}\n\nevent: error\ndata: {"message": "network policy denied the tool"}\n\n']);
    const end = await runTurn({ fetcher, path: "/p", message: "x", onEvent: (e, d) => seen.push([e, d]) });
    expect(seen[1][1].transport).toBeUndefined();
    expect(end.transport).toBeUndefined();
  });

  test("an abort before the first byte is a cancelled turn, not an error event", async () => {
    const seen: string[] = [];
    const controller = new AbortController();
    const fetcher = async (_p: string, init?: RequestInit) => { controller.abort(); throw new DOMException("The user aborted a request.", "AbortError"); };
    const end = await runTurn({ fetcher, path: "/p", message: "x", signal: controller.signal, onEvent: (e) => seen.push(e) });
    expect(seen).toEqual([]);
    expect(end).toEqual({ status: "cancelled" });
  });

  test("a final frame without its trailing blank line is still delivered", async () => {
    const seen: string[] = [];
    const fetcher = async () => sseResponse(['event: turn.started\ndata: {"turn_id": "t"}\n\nevent: turn.end\ndata: {"status": "completed", "usage": {}}\n']);
    const end = await runTurn({ fetcher, path: "/p", message: "x", onEvent: (e) => seen.push(e) });
    expect(seen).toEqual(["turn.started", "turn.end"]);
    expect(end.status).toBe("completed");
  });

  test("a thrown fetch surfaces as an error event, never as a rejection", async () => {
    const seen: string[] = [];
    const fetcher = async () => { throw new TypeError("Failed to fetch"); };
    const end = await runTurn({ fetcher, path: "/p", message: "x", onEvent: (e, d) => seen.push(`${e}:${d.message}`) });
    expect(seen).toEqual(["error:Failed to fetch"]);
    expect(end).toMatchObject({ status: "error", transport: true });
  });
});
