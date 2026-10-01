import { describe, expect, test } from "vitest";
import { createSseParser } from "@/lib/sse-parse";

describe("createSseParser", () => {
  test("parses events split across chunks and ignores keepalive comments", () => {
    const p = createSseParser();
    const a = p.feed('event: turn.started\ndata: {"session_id": "s1"}\n\n: keepalive\n\nevent: text.de');
    expect(a).toEqual([{ event: "turn.started", data: { session_id: "s1" } }]);
    const b = p.feed('lta\ndata: {"delta": "hel"}\n\nevent: text.delta\ndata: {"delta": "lo"}\n\n');
    expect(b.map((e) => e.data.delta)).toEqual(["hel", "lo"]);
  });

  test("joins multi-line data and tolerates non-JSON payloads and CRLF", () => {
    const p = createSseParser();
    const evs = p.feed('event: notice\r\ndata: {"message":\r\ndata: "two lines"}\r\n\r\nevent: error\ndata: not json\n\n');
    expect(evs).toEqual([
      { event: "notice", data: { message: "two lines" } },
      { event: "error", data: { raw: "not json" } },
    ]);
  });

  test("a data block without an event name is a 'message'", () => {
    expect(createSseParser().feed('data: {"x": 1}\n\n')).toEqual([{ event: "message", data: { x: 1 } }]);
  });
});
