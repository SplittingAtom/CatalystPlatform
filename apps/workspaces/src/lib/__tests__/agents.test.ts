import { describe, expect, test } from "vitest";
import { agentPresence, isSessionId, sessionLabel, turnPath } from "@/lib/agents";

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

describe("ids", () => {
  test("session ids from the URL are validated and paths are encoded", () => {
    expect(isSessionId("3dc2bf53-689f-4878-bb4e-5a402c6938db")).toBe(true);
    expect(isSessionId("0123456789abcdef0123456789abcdef")).toBe(true);
    expect(isSessionId("../definitions")).toBe(false);
    expect(isSessionId("")).toBe(false);
    expect(turnPath("a b", "x/y")).toBe("/agents/a%20b/sessions/x%2Fy/turns");
  });
});

describe("sessionLabel", () => {
  test("uses the title, else a dated placeholder", () => {
    expect(sessionLabel({ id: "a", title: "Lake check", created_at: "2026-10-01T05:00:00Z" })).toBe("Lake check");
    expect(sessionLabel({ id: "a", title: null, created_at: "2026-10-01T05:00:00Z" })).toMatch(/^Session · /);
  });
});
