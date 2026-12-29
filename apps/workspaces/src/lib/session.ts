"use client";

/**
 * Shared-domain SSO with BFF-backed refresh: the Catalyst app writes the
 * GoTrue JWT to the `catalyst_token` cookie on `.atom.splittingatom.io`;
 * this app reads it and sends it as a bearer to the BFF (served same-origin
 * under /bff). While that token is valid, `establishSession()` trades it for
 * an httpOnly `foundry_session` cookie; from then on `getFreshToken()` mints
 * new access tokens through POST /bff/auth/refresh, so working in Foundry
 * never requires reopening the datalake tab after the 1-hour JWT expiry.
 */

export const BFF_BASE = "/bff";

/** Refresh when the token has less than this long left to live. */
const REFRESH_SKEW_MS = 60_000;

/** Same-origin WebSocket URL under the BFF (ws:// or wss:// per page scheme). */
export function bffWsUrl(path: string): string {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}${BFF_BASE}${path}`;
}

export function getSessionToken(): string | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie.match(/(?:^|;\s*)catalyst_token=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : null;
}

function jwtPayload(token: string): Record<string, unknown> | null {
  try {
    return JSON.parse(
      atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/")),
    );
  } catch {
    return null;
  }
}

function isFresh(token: string): boolean {
  const exp = jwtPayload(token)?.exp;
  return typeof exp === "number" && exp * 1000 - Date.now() > REFRESH_SKEW_MS;
}

let refreshInFlight: Promise<string | null> | null = null;

/**
 * Mint a fresh access token from the httpOnly foundry_session cookie.
 * The BFF re-syncs the catalyst_token cookie on success. Returns null when
 * there is no (or an expired) session — the caller falls back to sign-in.
 * Concurrent callers share one request.
 */
async function refreshAccessToken(): Promise<string | null> {
  if (refreshInFlight) return refreshInFlight;
  refreshInFlight = (async () => {
    try {
      const resp = await fetch(`${BFF_BASE}/auth/refresh`, {
        method: "POST",
        // Custom header → CORS preflight → same-site pages on sibling
        // subdomains can't trigger a cookie re-issue (BFF requires it).
        headers: { "X-Foundry-Session": "1" },
      });
      if (!resp.ok) return null;
      const body = (await resp.json()) as { access_token?: string };
      return typeof body.access_token === "string" ? body.access_token : null;
    } catch {
      // Network blip, not a rejection — fall back to whatever token exists
      // rather than presenting a signed-in user with the sign-in card.
      return getSessionToken();
    }
  })().finally(() => {
    refreshInFlight = null;
  });
  return refreshInFlight;
}

/**
 * The current access token, refreshed through the BFF session when the
 * cookie's token is missing or about to expire. Null = genuinely signed out.
 */
export async function getFreshToken(): Promise<string | null> {
  const token = getSessionToken();
  if (token && isFresh(token)) return token;
  return refreshAccessToken();
}

let establishedWith: string | null = null;

/**
 * Trade the (still-valid) datalake token for an httpOnly BFF session cookie.
 * Called from AppNav so every entry point arms the refresh path while the
 * 1-hour token is alive. Keyed by token, so a user who signs into the
 * datalake AFTER opening Foundry (or switches accounts) still gets a session
 * on the next page interaction. Failure is non-fatal — the user simply keeps
 * today's behavior until the next visit. BFF-minted tokens (iss foundry-bff)
 * are skipped: they refresh sessions, they can't create them.
 */
export async function establishSession(): Promise<void> {
  const token = getSessionToken();
  if (!token || !isFresh(token) || establishedWith === token) return;
  if (jwtPayload(token)?.iss === "foundry-bff") return;
  establishedWith = token;
  try {
    await fetch(`${BFF_BASE}/auth/session`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    });
  } catch {
    /* non-fatal: refresh will report 401 later if no session exists */
  }
}

/** Clear the BFF session + shared cookies (server-side, incl. httpOnly). */
export async function endSession(): Promise<void> {
  try {
    await fetch(`${BFF_BASE}/auth/logout`, { method: "POST" });
  } catch {
    /* best-effort — the caller clears the JS-visible cookie regardless */
  }
}

/**
 * Authenticated same-origin fetch against the BFF: attaches a fresh bearer,
 * and on a 401 (e.g. token revoked server-side) refreshes once and retries.
 * Throws SessionError only when the session is truly gone.
 */
export async function authedBffFetch(
  path: string,
  init?: RequestInit,
): Promise<Response> {
  const token = await getFreshToken();
  if (!token) throw new SessionError("no catalyst session");
  const attempt = (bearer: string) => {
    // Headers-safe merge: spreading a Headers instance would drop everything.
    const headers = new Headers(init?.headers);
    headers.set("Authorization", `Bearer ${bearer}`);
    return fetch(`${BFF_BASE}${path}`, { ...init, headers });
  };
  let resp = await attempt(token);
  if (resp.status === 401) {
    const renewed = await refreshAccessToken();
    if (renewed) resp = await attempt(renewed);
  }
  if (resp.status === 401) throw new SessionError("session expired");
  return resp;
}

export async function bff<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await authedBffFetch(path, { ...init, headers });
  if (!resp.ok) {
    let detail = `request failed (${resp.status})`;
    try {
      detail = (await resp.json()).detail || detail;
    } catch {
      /* keep default */
    }
    throw new ApiError(detail, resp.status);
  }
  if (resp.status === 204) return undefined as T;
  return resp.json();
}

export class SessionError extends Error {}

/**
 * A non-2xx BFF response, carrying the HTTP status so callers can branch on
 * semantics the serving API leans on (409 slug taken, 429 quota, 400 artifact
 * rejection vs 502 validation-infra failure). Still an Error, so every
 * existing `(e as Error).message` call keeps working.
 */
export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

export function catalystLoginUrl(): string {
  const host = typeof window !== "undefined" ? window.location.hostname : "";
  const base = host.endsWith("atom.splittingatom.io")
    ? "https://catalyst.atom.splittingatom.io"
    : "http://localhost:3000";
  const returnTo = typeof window !== "undefined" ? window.location.href : "";
  return returnTo ? `${base}/login?returnTo=${encodeURIComponent(returnTo)}` : `${base}/login`;
}
