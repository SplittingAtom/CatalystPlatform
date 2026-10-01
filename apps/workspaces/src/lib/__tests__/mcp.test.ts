import { describe, expect, test } from "vitest";
import { connectionBadge, readPendingOAuth, toggleConnectionIds, toolRiskLabel, type McpConnection } from "@/lib/agents";
import { validateRegisterDraft } from "@/components/agents/register-server-form";

const conn = (over: Partial<McpConnection> = {}): McpConnection => ({
  id: "c1", registration_id: "r1", status: "connected", has_access_token: true, has_refresh_token: false, has_api_key: false,
  scopes: ["read"], expires_at: null, consented_tools_hash: "h", exposed_tools: ["echo_read"], ...over,
});

describe("MCP connections (D7) helpers", () => {
  test("toggleConnectionIds adds once and removes", () => {
    expect(toggleConnectionIds(["a"], "b", true)).toEqual(["a", "b"]);
    expect(toggleConnectionIds(["a", "b"], "b", true)).toEqual(["a", "b"]);
    expect(toggleConnectionIds(["a", "b"], "a", false)).toEqual(["b"]);
    expect(toggleConnectionIds(["stale", "a"], "b", true, ["a", "b"])).toEqual(["a", "b"]); // stale ids pruned
  });

  test("connectionBadge reflects consent and status", () => {
    expect(connectionBadge(null)).toEqual({ label: "not connected", tone: "neutral" });
    expect(connectionBadge(conn())).toEqual({ label: "connected · 1 tool exposed", tone: "success" });
    expect(connectionBadge(conn({ consented_tools_hash: null, exposed_tools: [] }))).toEqual({ label: "connected · consent pending", tone: "warning" });
    expect(connectionBadge(conn({ status: "needs_reconsent" }))).toEqual({ label: "needs re-consent", tone: "warning" });
    expect(connectionBadge(conn({ status: "error" })).tone).toBe("error");
  });

  test("toolRiskLabel mirrors the pod policy", () => {
    expect(toolRiskLabel({ readOnly: true, destructive: false, openWorld: false, hintsPresent: true }).label).toBe("read-only");
    expect(toolRiskLabel({ readOnly: false, destructive: true, openWorld: true, hintsPresent: false }).label).toMatch(/unannotated/);
    expect(toolRiskLabel({ readOnly: false, destructive: true, openWorld: false, hintsPresent: true }).label).toBe("destructive");
    expect(toolRiskLabel({ readOnly: false, destructive: false, openWorld: true, hintsPresent: true }).label).toBe("write · open-world");
  });

  test("readPendingOAuth validates the stored handoff", () => {
    expect(readPendingOAuth(null)).toBeNull();
    expect(readPendingOAuth("{not json")).toBeNull();
    expect(readPendingOAuth(JSON.stringify({ registration_id: "r", workspace_ref: "w" }))).toBeNull();
    expect(readPendingOAuth(JSON.stringify({ registration_id: "r", workspace_ref: "w", state: "s", name: "n" }))).toEqual({ registration_id: "r", workspace_ref: "w", state: "s", name: "n" });
  });

  test("validateRegisterDraft enforces name and https url", () => {
    expect(validateRegisterDraft({ name: "ok_name-1", url: "https://x.example.com/mcp", auth_kind: "oauth", scope: "personal" })).toEqual({});
    expect(validateRegisterDraft({ name: "bad name", url: "http://x/mcp", auth_kind: "oauth", scope: "personal" })).toEqual({ name: expect.any(String), url: expect.any(String) });
  });
});
