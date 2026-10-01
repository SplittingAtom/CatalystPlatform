import { describe, expect, test } from "vitest";
import { agentPresence, sessionLabel, sessionTitleFrom } from "@/lib/agents";

describe("agentPresence", () => {
  test("maps runtime status onto the rail indicator", () => {
    expect(agentPresence("ready")).toEqual({ label: "awake", dot: "success", pulse: false });
    expect(agentPresence("stopped")).toEqual({ label: "hibernated", dot: "neutral", pulse: false });
    expect(agentPresence("provisioning")).toEqual({ label: "waking", dot: "info", pulse: true });
    expect(agentPresence("starting")).toEqual({ label: "waking", dot: "info", pulse: true });
    expect(agentPresence("error")).toEqual({ label: "error", dot: "error", pulse: false });
    expect(agentPresence(undefined)).toEqual({ label: "unknown", dot: "neutral", pulse: false });
  });
});

describe("sessionLabel / sessionTitleFrom", () => {
  test("uses the title, else a dated placeholder", () => {
    expect(sessionLabel({ id: "a", title: "Lake check", created_at: "2026-10-01T05:00:00Z" })).toBe("Lake check");
    expect(sessionLabel({ id: "a", title: null, created_at: "2026-10-01T05:00:00Z" })).toMatch(/^Session · /);
  });
  test("derives a short title from the first message", () => {
    expect(sessionTitleFrom("  Show me   the top namespaces\nplease ")).toBe("Show me the top namespaces please");
    expect(sessionTitleFrom("x".repeat(200))).toHaveLength(80);
    expect(sessionTitleFrom("   ")).toBeNull();
  });
});
