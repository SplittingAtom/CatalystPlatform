/** MCP sign-in consent API. Both calls need the person's session token. */

import { API_BASE, getAuthToken } from "./client";
import { consentError, safeClientRedirect, type ConsentError } from "@/lib/oauth-consent";
import type { OAuthConsentRequest, OAuthDecision } from "@/types/oauth";

export type ConsentResult<T> = { ok: true; data: T } | { ok: false; error: ConsentError };

async function call<T>(requestId: string, init: RequestInit, read: (body: unknown) => T | null): Promise<ConsentResult<T>> {
  const token = getAuthToken();
  if (!token) return { ok: false, error: consentError(undefined, 401) };
  let response: Response;
  try {
    response = await fetch(`${API_BASE}/oauth/consent/${encodeURIComponent(requestId)}`, {
      ...init,
      cache: "no-store",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    });
  } catch {
    return { ok: false, error: consentError(undefined) };
  }
  const text = await response.text();
  if (!response.ok) return { ok: false, error: consentError(text, response.status) };
  let body: unknown;
  try {
    body = JSON.parse(text);
  } catch {
    return { ok: false, error: consentError(undefined) };
  }
  const data = read(body);
  return data === null ? { ok: false, error: consentError(undefined) } : { ok: true, data };
}

function isConsentRequest(body: unknown): body is OAuthConsentRequest {
  const b = body as Partial<OAuthConsentRequest> | null;
  return Boolean(
    b &&
      typeof b === "object" &&
      b.client &&
      typeof b.client.client_id === "string" &&
      b.resource &&
      typeof b.resource.address === "string" &&
      typeof b.redirect_host === "string" &&
      Array.isArray(b.scope) &&
      Array.isArray(b.already_granted) &&
      typeof b.consent_required === "boolean",
  );
}

/** What the application asks for. Does not spend the request. */
export function getConsentRequest(requestId: string): Promise<ConsentResult<OAuthConsentRequest>> {
  return call(requestId, { method: "GET" }, (body) => (isConsentRequest(body) ? body : null));
}

/** Approve, decline or continue. Answers with the address to send the browser to. */
export function decideConsent(requestId: string, decision: OAuthDecision): Promise<ConsentResult<string>> {
  return call(requestId, { method: "POST", body: JSON.stringify({ decision }) }, (body) =>
    safeClientRedirect((body as { redirect_to?: unknown } | null)?.redirect_to),
  );
}
