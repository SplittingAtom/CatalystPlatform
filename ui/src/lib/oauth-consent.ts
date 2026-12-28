/**
 * Pure helpers for the MCP sign-in consent page. No React / DOM dependencies.
 *
 * Consent is the only gate on which applications may connect, so what the
 * page says about an application has to rest on what Catalyst verified: the
 * address its metadata document was fetched from, and where the person will
 * be sent back to. The name is only what the application calls itself.
 */

import { parseApiError } from "@/lib/sso";
import type { OAuthConsentRequest } from "@/types/oauth";

export const CONSENT_PATH = "/oauth/consent";

/** Request ids are opaque; anything of another shape never reaches the API. */
const REQUEST_ID_RE = /^[A-Za-z0-9_-]{16,200}$/;

export function validRequestId(raw: string | null | undefined): string | null {
  return typeof raw === "string" && REQUEST_ID_RE.test(raw) ? raw : null;
}

/** The login page address that brings the person back to this request. */
export function loginUrlFor(requestId: string): string {
  const back = `${CONSENT_PATH}?request=${encodeURIComponent(requestId)}`;
  return `/login?returnTo=${encodeURIComponent(back)}`;
}

const LOOPBACK_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]"]);

/**
 * Where the browser may be sent after a decision: the application's own
 * redirect address, which the server only ever registers as https or as http
 * on this computer. Anything else (javascript:, data:, a relative path) is
 * refused here as well, so a faulty answer cannot run script on this origin.
 */
export function safeClientRedirect(raw: unknown): string | null {
  if (typeof raw !== "string" || raw === "") return null;
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return null;
  }
  if (url.username || url.password) return null;
  if (url.protocol === "https:") return url.toString();
  if (url.protocol === "http:" && LOOPBACK_HOSTS.has(url.hostname.toLowerCase())) return url.toString();
  return null;
}

export interface ScopeLine {
  scope: string;
  title: string;
  detail: string;
}

const SCOPE_LINES: Record<string, Omit<ScopeLine, "scope">> = {
  read: {
    title: "Read",
    detail: "See the data and settings you can see.",
  },
  write: {
    title: "Write",
    detail: "Change what you can change: create, update and delete on your behalf.",
  },
};

/** One line per requested scope, read first. Unknown scopes are shown as asked. */
export function scopeLines(scope: readonly string[]): ScopeLine[] {
  const order = ["read", "write"];
  return [...new Set(scope)]
    .sort((a, b) => (order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99) || a.localeCompare(b))
    .map((s) =>
      Object.prototype.hasOwnProperty.call(SCOPE_LINES, s)
        ? { scope: s, ...SCOPE_LINES[s] }
        : { scope: s, title: s, detail: "Access this application asks for by this name." },
    );
}

export interface ClientIdentity {
  /** True when Catalyst fetched the application's metadata from this address. */
  verified: boolean;
  /** The headline identity: the verified host, or a statement that there is none. */
  heading: string;
  /** The verified address in full, when there is one. */
  address: string | null;
  /** What the application calls itself, always labelled as its own claim. */
  claimedName: string | null;
  /** On what the identity rests. */
  trust: "verified" | "administrator" | "unverified";
  /** One sentence saying so. */
  note: string;
}

/**
 * How the page identifies the application. A verified host is the identity;
 * without one the page says so instead of promoting the claimed name.
 */
export function clientIdentity(request: Pick<OAuthConsentRequest, "client">): ClientIdentity {
  const { client } = request;
  const claimedName = client.name && client.name.trim() ? client.name.trim() : null;
  if (client.kind === "metadata_document" && client.verified_host) {
    return {
      verified: true,
      heading: client.verified_host,
      address: client.client_id,
      claimedName,
      trust: "verified",
      note: "Catalyst fetched this application's details from this address.",
    };
  }
  if (client.kind === "pre_registered") {
    return {
      verified: false,
      heading: "An application added by your administrator",
      address: null,
      claimedName,
      trust: "administrator",
      note: "An administrator registered it on this Catalyst. Its address is not checked at sign-in.",
    };
  }
  return {
    verified: false,
    heading: "An application whose address is not verified",
    address: null,
    claimedName,
    trust: "unverified",
    note: "It registered itself. Catalyst could not verify where it comes from.",
  };
}

/** Where the person is sent back to, in words. */
export function returnDestination(request: Pick<OAuthConsentRequest, "redirect_host" | "redirect_is_loopback">): string {
  return request.redirect_is_loopback
    ? `An application on this computer (${request.redirect_host})`
    : request.redirect_host;
}

/** Scopes asked for now that an earlier consent did not include. */
export function newScopes(request: Pick<OAuthConsentRequest, "scope" | "already_granted">): string[] {
  const had = new Set(request.already_granted);
  return request.scope.filter((s) => !had.has(s));
}

export const CONSENT_GENERIC_ERROR = "Sign-in is unavailable right now. Please try again from the application.";

const CONSENT_ERRORS: Record<string, string> = {
  request_expired: "This sign-in request has expired. Start again from the application.",
  client_blocked: "An administrator has blocked this application, so it cannot connect.",
  consent_required: "This application needs your approval.",
  disabled: "Sign-in for applications is switched off on this Catalyst.",
  invalid_request: "This sign-in request is not valid. Start again from the application.",
  rate_limited: "Too many attempts. Wait a minute and try again.",
  session_required: "Your session has ended. Sign in again to continue.",
  server_error: CONSENT_GENERIC_ERROR,
};

export interface ConsentError {
  code: string;
  message: string;
}

/** Fixed text for an API error; never echoes what the server or the URL said. */
export function consentError(raw: string | undefined, status?: number): ConsentError {
  const { code } = parseApiError(raw);
  let known = code && Object.prototype.hasOwnProperty.call(CONSENT_ERRORS, code) ? code : null;
  if (!known && status === 401) known = "session_required";
  if (!known && status === 429) known = "rate_limited";
  if (!known) known = "server_error";
  return { code: known, message: CONSENT_ERRORS[known] };
}
