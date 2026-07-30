import { describe, expect, it } from "vitest";
import {
  detectLevel, parseAnsiSpans, splitK8sTimestamp, stripAnsi,
} from "../src/lib/log-parse";

const ESC = "\x1b";

describe("parseAnsiSpans", () => {
  it("returns one plain span for unstyled input (the hot path)", () => {
    expect(parseAnsiSpans("hello world")).toEqual([{ text: "hello world" }]);
  });

  it("splits colored segments into styled spans", () => {
    const spans = parseAnsiSpans(`${ESC}[31mred${ESC}[0m plain`);
    expect(spans).toHaveLength(2);
    expect(spans[0]).toMatchObject({ text: "red", color: "#dc2626" });
    expect(spans[1].text).toBe(" plain");
    expect(spans[1].color).toBeUndefined();
  });

  it("carries bold/dim/underline and clears on reset", () => {
    const spans = parseAnsiSpans(`${ESC}[1;4mstrong${ESC}[0mrest`);
    expect(spans[0]).toMatchObject({ text: "strong", bold: true, underline: true });
    expect(spans[1]).toMatchObject({ text: "rest" });
    expect(spans[1].bold).toBeUndefined();
  });

  it("handles 256-color and truecolor foregrounds", () => {
    const spans = parseAnsiSpans(`${ESC}[38;5;196mred256${ESC}[38;2;1;2;3mtc`);
    expect(spans[0].color).toBe("rgb(255,0,0)");
    expect(spans[1].color).toBe("rgb(1,2,3)");
  });

  it("applies background colors independently of foreground", () => {
    const spans = parseAnsiSpans(`${ESC}[41;37mtext`);
    expect(spans[0]).toMatchObject({ background: "#dc2626", color: "#9ca3af" });
  });

  it("strips non-SGR escapes (cursor moves, OSC titles) without losing text", () => {
    expect(parseAnsiSpans(`${ESC}[2Jcleared`)).toEqual([{ text: "cleared" }]);
    expect(parseAnsiSpans(`${ESC}]0;title\x07visible`)).toEqual([{ text: "visible" }]);
  });

  it("an empty SGR (ESC[m) acts as reset", () => {
    const spans = parseAnsiSpans(`${ESC}[31mred${ESC}[mplain`);
    expect(spans[1]).toMatchObject({ text: "plain" });
    expect(spans[1].color).toBeUndefined();
  });
});

describe("stripAnsi", () => {
  it("removes SGR, cursor and OSC sequences", () => {
    expect(stripAnsi(`${ESC}[31mred${ESC}[0m ${ESC}[2K${ESC}]0;t\x07ok`)).toBe("red ok");
  });
  it("leaves clean lines untouched", () => {
    expect(stripAnsi("clean")).toBe("clean");
  });
});

describe("detectLevel", () => {
  it.each([
    ["2026-07-30 ERROR something broke", "error"],
    ["[E 10:22:33 ServerApp] boom", "error"],
    ["Traceback (most recent call last):", "error"],
    ["WARN slow query", "warn"],
    ["[W 2026-07-30] deprecation", "warn"],
    ["DEBUG verbose detail", "debug"],
    ["[I 2026-07-30 10:22:33 ServerApp] ready", "info"],
    ["INFO started", "info"],
  ])("%s → %s", (line, level) => {
    expect(detectLevel(line)).toBe(level);
  });

  it("returns undefined for plain output", () => {
    expect(detectLevel("hello from the notebook")).toBeUndefined();
  });

  it("sees through ANSI-colored level tokens", () => {
    expect(detectLevel(`${ESC}[31mERROR${ESC}[0m red alert`)).toBe("error");
  });

  it("ERROR buried deep in a huge payload line is not scanned", () => {
    const line = `x`.repeat(500) + " ERROR late";
    expect(detectLevel(line)).toBeUndefined();
  });
});

describe("splitK8sTimestamp", () => {
  it("splits an RFC3339 prefix from timestamps=true output", () => {
    const r = splitK8sTimestamp("2026-07-30T20:44:55.639123456Z [I] ready");
    expect(r.ts).toBe("2026-07-30T20:44:55.639123456Z");
    expect(r.text).toBe("[I] ready");
  });
  it("passes through lines without a timestamp", () => {
    expect(splitK8sTimestamp("no ts here")).toEqual({ text: "no ts here" });
  });
});
