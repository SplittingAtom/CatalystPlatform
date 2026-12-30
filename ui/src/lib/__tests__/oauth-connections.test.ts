import { describe, expect, it } from "vitest";
import {
  CONNECTIONS_GENERIC_ERROR,
  accessLabel,
  connectionLabel,
  connectionsByClient,
  connectionsError,
  lastUsedLabel,
  lifetimeProblem,
  switchOffWarning,
} from "../oauth-connections";
import type { OAuthConnection } from "@/types/oauth";

const verified = {
  name: "Kaiju",
  kind: "metadata_document",
  client_id: "https://kaiju.example.test/client.json",
  verified_host: "kaiju.example.test",
};

describe("connectionLabel", () => {
  it("names a verified application by its host, with its own name second", () => {
    expect(connectionLabel(verified)).toEqual({
      heading: "kaiju.example.test",
      claimedName: "Kaiju",
      trust: "verified",
    });
  });

  it("never promotes a claimed name to the heading", () => {
    for (const kind of ["dynamic", "pre_registered", "something_new"]) {
      const label = connectionLabel({ name: "accounts.google.com", kind, client_id: "cmcp_client_x", verified_host: null });
      expect(label.heading).not.toContain("google");
      expect(label.claimedName).toBe("accounts.google.com");
      expect(label.trust).not.toBe("verified");
    }
  });

  it("does not trust a host sent for a kind that cannot have one", () => {
    const label = connectionLabel({ name: "X", kind: "dynamic", client_id: "c", verified_host: "bank.example" });
    expect(label.heading).not.toContain("bank.example");
    expect(label.trust).toBe("unverified");
  });

  it("reads the admin list's client_name too, and says who added a pre-registered one", () => {
    const label = connectionLabel({ client_name: "Desk", kind: "pre_registered", client_id: "c", verified_host: null });
    expect(label).toMatchObject({ claimedName: "Desk", trust: "administrator" });
  });
});

describe("accessLabel", () => {
  it("says read or read and write", () => {
    expect(accessLabel(["read"])).toBe("Read");
    expect(accessLabel(["write", "read"])).toBe("Read and write");
    expect(accessLabel(["write"])).toBe("Read and write");
  });
  it("shows anything else as issued instead of hiding it", () => {
    expect(accessLabel(["read", "admin"])).toBe("Read, admin");
    expect(accessLabel([])).toBe("None");
  });
});

describe("lastUsedLabel", () => {
  const now = new Date(2027, 0, 20, 9, 0);
  it("covers never, today, yesterday, days and older", () => {
    expect(lastUsedLabel(null, now)).toBe("Never");
    expect(lastUsedLabel(new Date(2027, 0, 20, 0, 5).toISOString(), now)).toBe("Today");
    expect(lastUsedLabel(new Date(2027, 0, 19, 23, 55).toISOString(), now)).toBe("Yesterday");
    expect(lastUsedLabel(new Date(2027, 0, 15, 12, 0).toISOString(), now)).toBe("5 days ago");
    expect(lastUsedLabel(new Date(2026, 9, 1).toISOString(), now)).toBe(new Date(2026, 9, 1).toLocaleDateString());
  });
  it("does not render an unreadable date as a date", () => {
    expect(lastUsedLabel("not a date", now)).toBe("Unknown");
  });
});

describe("connectionsError", () => {
  it("maps known codes and never shows the raw body", () => {
    expect(connectionsError(JSON.stringify({ detail: { code: "rate_limited", message: "x" } }))).toMatch(/Too many/);
    const raw = JSON.stringify({ detail: { code: "boom", message: "<script>cmcp_at_secret</script>" } });
    expect(connectionsError(raw)).toBe(CONNECTIONS_GENERIC_ERROR);
    expect(connectionsError("TypeError: failed to fetch")).toBe(CONNECTIONS_GENERIC_ERROR);
    expect(connectionsError(undefined)).toBe(CONNECTIONS_GENERIC_ERROR);
  });
});

describe("lifetimeProblem", () => {
  it("accepts the defaults and the limits", () => {
    expect(lifetimeProblem(30, 90)).toBeNull();
    expect(lifetimeProblem(1, 1)).toBeNull();
    expect(lifetimeProblem(365, 365)).toBeNull();
  });
  it("refuses out-of-range, fractional and inverted values", () => {
    for (const [refresh, max] of [[0, 90], [30, 366], [1.5, 90], [NaN, 90], [91, 90]]) {
      expect(lifetimeProblem(refresh, max)).not.toBeNull();
    }
  });
});

describe("connectionsByClient", () => {
  it("groups by the application's id, not by its name", () => {
    const make = (id: string, clientId: string): OAuthConnection => ({
      id,
      client: { id: clientId, name: "Same name", kind: "dynamic", client_id: clientId, verified_host: null, blocked: false },
      resource: { address: "https://x/mcp", name: "X" },
      scope: ["read"],
      connected_at: null,
      last_used_at: null,
      expires_at: null,
    });
    const grouped = connectionsByClient([make("1", "a"), make("2", "b"), make("3", "a")]);
    expect(grouped.get("a")?.map((c) => c.id)).toEqual(["1", "3"]);
    expect(grouped.get("b")?.length).toBe(1);
  });
});

describe("switchOffWarning", () => {
  const to = (id: string, person: string, name: string, kind?: "mcp" | "web") =>
    ({ id, user: { id: person, email: null }, resource: { address: name, name, kind } }) as unknown as OAuthConnection;
  const all = [to("1", "a", "Catalyst", "mcp"), to("2", "a", "Hadron", "web"), to("3", "b", "Hadron", "web"), to("4", "b", "Foundry")];

  it("counts only what that switch stops, and says what keeps working", () => {
    expect(switchOffWarning("mcp", all)).toMatch(/^2 connected applications will stop.*Web applications and API keys keep working/);
    expect(switchOffWarning("web", all)).toMatch(/^2 people signed in to Hadron will be refused.*MCP sign-in and API keys keep working/);
  });
  it("reads well for one and for none", () => {
    expect(switchOffWarning("mcp", all.slice(0, 1))).toMatch(/^1 connected application will/);
    expect(switchOffWarning("web", [])).toMatch(/^0 people signed in will/);
  });
});
