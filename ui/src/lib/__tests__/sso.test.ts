import { describe, it, expect } from "vitest";
import {
  ssoErrorMessage,
  SSO_GENERIC_ERROR,
  safeReturnTo,
  buildSsoStartUrl,
  parseApiError,
  adminErrorMessage,
  isGuid,
  ssoLinkBanner,
} from "../sso";

describe("ssoLinkBanner", () => {
  it("names the exact account being linked", () => {
    const text = ssoLinkBanner({ provider_name: "Microsoft", email: "alice@contoso.com" });
    expect(text).toContain("alice@contoso.com");
    expect(text).toContain("Microsoft");
  });
});

describe("ssoErrorMessage", () => {
  it("maps known codes", () => {
    expect(ssoErrorMessage("mfa_missing")).toMatch(/multi-factor/);
    expect(ssoErrorMessage("not_allowed")).toMatch(/administrator/);
    expect(ssoErrorMessage("link_unavailable")).toMatch(/isn't linked/);
    expect(ssoErrorMessage("link_unavailable")).not.toEqual(ssoErrorMessage("not_allowed"));
  });
  it("returns generic message for unknown codes without echoing", () => {
    const msg = ssoErrorMessage("<script>alert(1)</script>");
    expect(msg).toBe(SSO_GENERIC_ERROR);
    expect(msg).not.toContain("script");
  });
  it("ignores prototype keys", () => {
    expect(ssoErrorMessage("constructor")).toBe(SSO_GENERIC_ERROR);
  });
  it("returns null when absent", () => {
    expect(ssoErrorMessage(null)).toBeNull();
    expect(ssoErrorMessage("")).toBeNull();
  });
});

describe("safeReturnTo", () => {
  it("defaults to /", () => {
    expect(safeReturnTo(null)).toBe("/");
    expect(safeReturnTo("")).toBe("/");
  });
  it("allows relative paths", () => {
    expect(safeReturnTo("/query?x=1")).toBe("/query?x=1");
  });
  it("rejects protocol-relative and backslash tricks", () => {
    expect(safeReturnTo("//evil.com")).toBe("/");
    expect(safeReturnTo("/\\evil.com")).toBe("/");
  });
  it("allows allowlisted absolute hosts", () => {
    expect(safeReturnTo("https://foundry.atom.splittingatom.io/p/1")).toBe(
      "https://foundry.atom.splittingatom.io/p/1",
    );
  });
  it("allows http/localhost targets only when running on localhost", () => {
    expect(safeReturnTo("http://localhost:3000/x", "localhost")).toBe("http://localhost:3000/x");
    expect(safeReturnTo("http://localhost:3000/x", "catalyst.atom.splittingatom.io")).toBe("/");
    expect(safeReturnTo("http://foundry.atom.splittingatom.io/p", "catalyst.atom.splittingatom.io")).toBe("/");
    expect(safeReturnTo("http://foundry.atom.splittingatom.io/p", "localhost")).toBe("/");
  });
  it("rejects backslashes in relative paths", () => {
    expect(safeReturnTo("/a\\b")).toBe("/");
  });
  it("rejects other hosts, lookalikes, schemes and userinfo", () => {
    expect(safeReturnTo("https://evil.com")).toBe("/");
    expect(safeReturnTo("https://foundry.atom.splittingatom.io.evil.com/")).toBe("/");
    expect(safeReturnTo("javascript:alert(1)")).toBe("/");
    expect(safeReturnTo("https://catalyst.atom.splittingatom.io@evil.com/")).toBe("/");
    expect(safeReturnTo("not a url")).toBe("/");
  });
});

describe("buildSsoStartUrl", () => {
  it("encodes returnTo and slug", () => {
    expect(buildSsoStartUrl("https://api", "entra", "https://foundry.atom.splittingatom.io/a?b=1")).toBe(
      "https://api/auth/sso/start/entra?returnTo=https%3A%2F%2Ffoundry.atom.splittingatom.io%2Fa%3Fb%3D1",
    );
  });
  it("sanitizes bad returnTo", () => {
    expect(buildSsoStartUrl("https://api", "entra", "https://evil.com")).toContain("returnTo=%2F");
  });
});

describe("parseApiError / adminErrorMessage", () => {
  it("parses structured detail", () => {
    expect(parseApiError('{"detail":{"code":"x","message":"m"}}')).toEqual({ code: "x", message: "m" });
  });
  it("parses string detail and plain text", () => {
    expect(parseApiError('{"detail":"nope"}')).toEqual({ code: null, message: "nope" });
    expect(parseApiError("boom")).toEqual({ code: null, message: "boom" });
  });
  it("maps mapping_escalation", () => {
    expect(adminErrorMessage('{"detail":{"code":"mapping_escalation","message":"x"}}')).toMatch(
      /can't be mapped from Entra/,
    );
  });
});

describe("isGuid", () => {
  it("validates", () => {
    expect(isGuid("123e4567-e89b-12d3-a456-426614174000")).toBe(true);
    expect(isGuid("common")).toBe(false);
  });
});
