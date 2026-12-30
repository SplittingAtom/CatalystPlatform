/** MCP sign-in consent API. Both calls need the person's session token. */

import { API_BASE, fetchApi, getAuthToken } from "./client";
import { consentError, safeClientRedirect, type ConsentError } from "@/lib/oauth-consent";
import type {
  OAuthAdminClient,
  OAuthConnection,
  OAuthConsentRequest,
  OAuthDecision,
  OAuthSignInSettings,
} from "@/types/oauth";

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

// -- Connected applications and administration (CAT-360) ----------------------

const NO_STORE: RequestInit = { cache: "no-store" };

export const listMyConnections = () =>
  fetchApi<{ connections: OAuthConnection[] }>("/oauth/connections", NO_STORE);

export const disconnectMyConnection = (id: string) =>
  fetchApi<{ disconnected: boolean }>(`/oauth/connections/${encodeURIComponent(id)}`, { method: "DELETE" });

export const listAllConnections = () =>
  fetchApi<{ connections: OAuthConnection[] }>("/oauth/admin/connections", NO_STORE);

export const revokeConnection = (id: string) =>
  fetchApi<{ disconnected: boolean }>(`/oauth/admin/connections/${encodeURIComponent(id)}`, { method: "DELETE" });

export const listOAuthClients = () => fetchApi<{ clients: OAuthAdminClient[] }>("/oauth/admin/clients", NO_STORE);

export const setOAuthClientBlocked = (id: string, blocked: boolean) =>
  fetchApi<OAuthAdminClient>(`/oauth/admin/clients/${encodeURIComponent(id)}/${blocked ? "block" : "unblock"}`, {
    method: "POST",
  });

export const getOAuthSettings = () => fetchApi<OAuthSignInSettings>("/oauth/admin/settings", NO_STORE);

export const saveOAuthSettings = (
  change: Partial<Pick<OAuthSignInSettings, "enabled" | "web_enabled" | "dynamic_registration" | "refresh_days" | "max_days">>,
) => fetchApi<OAuthSignInSettings>("/oauth/admin/settings", { method: "PUT", body: JSON.stringify(change) });
