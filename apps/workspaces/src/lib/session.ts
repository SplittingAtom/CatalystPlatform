"use client";

/**
 * Shared-domain SSO: the Catalyst app writes the GoTrue JWT to the
 * `catalyst_token` cookie on `.atom.splittingatom.io`; this app reads it
 * (no separate login) and sends it as a bearer to the BFF, which is served
 * same-origin under /bff.
 */

export const BFF_BASE = "/bff";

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

export async function bff<T>(path: string, init?: RequestInit): Promise<T> {
  const token = getSessionToken();
  if (!token) throw new SessionError("no catalyst session");
  const resp = await fetch(`${BFF_BASE}${path}`, {
    ...init,
    headers: {
      ...(init?.headers || {}),
      Authorization: `Bearer ${token}`,
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
    },
  });
  if (resp.status === 401) throw new SessionError("session expired");
  if (!resp.ok) {
    let detail = `request failed (${resp.status})`;
    try {
      detail = (await resp.json()).detail || detail;
    } catch {
      /* keep default */
    }
    throw new Error(detail);
  }
  if (resp.status === 204) return undefined as T;
  return resp.json();
}

export class SessionError extends Error {}

export function catalystLoginUrl(): string {
  const host = typeof window !== "undefined" ? window.location.hostname : "";
  const base = host.endsWith("atom.splittingatom.io")
    ? "https://catalyst.atom.splittingatom.io"
    : "http://localhost:3000";
  return `${base}/login`;
}
