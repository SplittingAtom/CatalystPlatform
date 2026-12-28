import { describe, it, expect } from "vitest";
import {
  clientIdentity,
  consentError,
  CONSENT_GENERIC_ERROR,
  loginUrlFor,
  newScopes,
  returnDestination,
  safeClientRedirect,
  scopeLines,
  validRequestId,
} from "../oauth-consent";
import { safeReturnTo } from "../sso";
import type { OAuthConsentClient } from "@/types/oauth";

const client = (over: Partial<OAuthConsentClient>): { client: OAuthConsentClient } => ({
  client: {
    name: "Example",
    kind: "metadata_document",
    client_id: "https://app.example.com/oauth/client.json",
    verified_host: "app.example.com",
    client_uri: null,
    first_seen_at: null,
    ...over,
  },
});

describe("validRequestId", () => {
  it("accepts opaque ids", () => {
    expect(validRequestId("Zk3vY1q8Qw2n_-AbCdEf0123")).toBe("Zk3vY1q8Qw2n_-AbCdEf0123");
  });
  it("refuses anything that could change the API path or carry markup", () => {
    for (const bad of [null, undefined, "", "short", "../../auth/me/aaaaaaaaaaaa", "abc def ghi jkl mno pqr", "a".repeat(201),
      "aaaaaaaaaaaaaaaa?x=1", "aaaaaaaaaaaaaaaa#x", "<script>aaaaaaaaaaaaaaaa", "aaaaaaaaaaaaaaaa%2F.."]) {
      expect(validRequestId(bad)).toBeNull();
    }
  });
});

describe("loginUrlFor", () => {
  it("returns through the login page to the same request", () => {
    const url = loginUrlFor("Zk3vY1q8Qw2n_-AbCdEf0123");
    expect(url).toBe("/login?returnTo=%2Foauth%2Fconsent%3Frequest%3DZk3vY1q8Qw2n_-AbCdEf0123");
    // The login page's own rule keeps the destination, query included.
    const returnTo = new URLSearchParams(url.split("?")[1]).get("returnTo");
    expect(safeReturnTo(returnTo, "catalyst.example.com")).toBe("/oauth/consent?request=Zk3vY1q8Qw2n_-AbCdEf0123");
  });
});

describe("safeClientRedirect", () => {
  it("allows https and http on this computer", () => {
    expect(safeClientRedirect("https://app.example.com/cb?code=x&state=y")).toBe("https://app.example.com/cb?code=x&state=y");
    expect(safeClientRedirect("http://127.0.0.1:51234/callback?code=x")).toBe("http://127.0.0.1:51234/callback?code=x");
    expect(safeClientRedirect("http://localhost:8123/callback?error=access_denied")).toBe(
      "http://localhost:8123/callback?error=access_denied",
    );
  });
  it("refuses everything else", () => {
    for (const bad of [
      "javascript:alert(1)",
      "JaVaScRiPt:alert(1)",
      "data:text/html,<script>alert(1)</script>",
      "vbscript:x",
      "file:///etc/passwd",
      "http://app.example.com/cb",
      "http://localhost.evil.example/cb",
      "http://127.0.0.1.evil.example/cb",
      "https://user:pw@app.example.com/cb",
      "/relative",
      "//evil.example/cb",
      "",
      null,
      undefined,
      42,
      { href: "https://app.example.com" },
    ]) {
      expect(safeClientRedirect(bad)).toBeNull();
    }
  });
});

describe("clientIdentity", () => {
  it("identifies a metadata-document client by the address its document came from", () => {
    const id = clientIdentity(client({ name: "Totally Your Bank" }));
    expect(id.verified).toBe(true);
    expect(id.heading).toBe("app.example.com");
    expect(id.address).toBe("https://app.example.com/oauth/client.json");
    expect(id.heading).not.toContain("Bank");
    expect(id.claimedName).toBe("Totally Your Bank");
  });
  it("never promotes a claimed name to the identity", () => {
    for (const kind of ["dynamic", "pre_registered", "something_new"]) {
      const id = clientIdentity(client({ kind, verified_host: null, name: "Claude Code" }));
      expect(id.verified).toBe(false);
      expect(id.heading).not.toContain("Claude");
      expect(id.address).toBeNull();
      expect(id.claimedName).toBe("Claude Code");
    }
  });
  it("says who added a client the administrator registered, and that a self-registered one is unverified", () => {
    const added = clientIdentity(client({ kind: "pre_registered", verified_host: null }));
    expect(added.heading).toBe("An application added by your administrator");
    expect(added.trust).toBe("administrator");
    const self = clientIdentity(client({ kind: "dynamic", verified_host: null }));
    expect(self.heading).toBe("An application whose address is not verified");
    expect(self.trust).toBe("unverified");
    expect(clientIdentity(client({})).trust).toBe("verified");
  });
  it("does not trust a verified_host on a client that is not a metadata-document client", () => {
    const id = clientIdentity(client({ kind: "dynamic", verified_host: "trusted.example.com" }));
    expect(id.verified).toBe(false);
    expect(id.heading).not.toContain("trusted.example.com");
  });
  it("says so when no name is given", () => {
    expect(clientIdentity(client({ name: null })).claimedName).toBeNull();
    expect(clientIdentity(client({ name: "   " })).claimedName).toBeNull();
  });
});

describe("returnDestination", () => {
  it("names the host, and says when it is this computer", () => {
    expect(returnDestination({ redirect_host: "app.example.com", redirect_is_loopback: false })).toBe("app.example.com");
    expect(returnDestination({ redirect_host: "127.0.0.1", redirect_is_loopback: true })).toBe(
      "An application on this computer (127.0.0.1)",
    );
  });
});

describe("scopeLines and newScopes", () => {
  it("lists read before write, once each", () => {
    expect(scopeLines(["write", "read", "write"]).map((l) => l.scope)).toEqual(["read", "write"]);
    expect(scopeLines(["read"])[0].title).toBe("Read");
  });
  it("shows a scope it does not know as asked, without prototype surprises", () => {
    const [line] = scopeLines(["constructor"]);
    expect(line.title).toBe("constructor");
  });
  it("finds what an earlier consent did not include", () => {
    expect(newScopes({ scope: ["read", "write"], already_granted: ["read"] })).toEqual(["write"]);
    expect(newScopes({ scope: ["read"], already_granted: [] })).toEqual(["read"]);
  });
});

describe("consentError", () => {
  const body = (code: string, message = "x") => JSON.stringify({ detail: { code, message } });
  it("maps the API's codes to fixed text", () => {
    expect(consentError(body("client_blocked"), 403)).toEqual({
      code: "client_blocked",
      message: "An administrator has blocked this application, so it cannot connect.",
    });
    expect(consentError(body("request_expired"), 410).message).toMatch(/expired/);
    expect(consentError(body("disabled"), 404).message).toMatch(/switched off/);
  });
  it("never echoes what the server said", () => {
    const e = consentError(body("client_blocked", "<img src=x onerror=alert(1)>"), 403);
    expect(e.message).not.toContain("<img");
    const unknown = consentError(body("<script>", "<script>alert(1)</script>"), 400);
    expect(unknown).toEqual({ code: "server_error", message: CONSENT_GENERIC_ERROR });
    expect(consentError("<html>502 Bad Gateway</html>", 502).message).toBe(CONSENT_GENERIC_ERROR);
    expect(consentError(body("constructor"), 400).code).toBe("server_error");
  });
  it("tells an ended session and a rate limit apart by status", () => {
    expect(consentError(JSON.stringify({ detail: "Not authenticated" }), 401).code).toBe("session_required");
    expect(consentError(undefined, 429).code).toBe("rate_limited");
    expect(consentError(undefined).code).toBe("server_error");
  });
});
