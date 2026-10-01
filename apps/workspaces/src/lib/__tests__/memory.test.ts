import { describe, expect, test } from "vitest";
import { indexCapMessage, indexLineCount, isTopicPath } from "@/lib/agents";

describe("memory files (D11) helpers", () => {
  test("indexLineCount counts like a user", () => {
    expect(indexLineCount("")).toBe(0);
    expect(indexLineCount("a")).toBe(1);
    expect(indexLineCount("a\nb\n")).toBe(2);
    expect(indexLineCount("a\nb")).toBe(2);
    expect(indexLineCount("a\rb\rc")).toBe(3); // CR-only text cannot dodge the cap
    expect(indexLineCount("a\r\nb\r\n")).toBe(2);
  });
  test("indexCapMessage mirrors the server cap", () => {
    const ok = Array.from({ length: 200 }, (_, i) => `- ${i}`).join("\n") + "\n";
    expect(indexCapMessage("MEMORY.md", ok)).toBeNull();
    expect(indexCapMessage("MEMORY.md", ok + "- more\n")).toMatch(/201 lines.*capped at 200/);
    expect(indexCapMessage("topics/x.md", ok + "- more\n")).toBeNull();
  });
  test("isTopicPath", () => {
    expect(isTopicPath("topics/project-x.md")).toBe(true);
    expect(isTopicPath("topics/../x.md")).toBe(false);
    expect(isTopicPath("MEMORY.md")).toBe(false);
  });
});
