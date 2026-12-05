/** Entra SSO API client. Public endpoints use plain fetch; admin ones use fetchApi. */

import { API_BASE, fetchApi } from "./client";
import type {
  SsoExchangeResponse,
  SsoIdentity,
  SsoLinkIntent,
  SsoMapping,
  SsoProvider,
  SsoProviderInput,
  SsoPublicProvider,
  SsoTestResult,
  SsoUserIdentities,
} from "@/types/sso";

const ADMIN = "/auth/sso/admin";

/** Public: enabled providers for the login page. Failures yield []. */
export async function listPublicSsoProviders(): Promise<SsoPublicProvider[]> {
  try {
    const res = await fetch(`${API_BASE}/auth/sso/providers`);
    if (!res.ok) return [];
    const body = (await res.json()) as { providers?: SsoPublicProvider[] };
    return Array.isArray(body.providers) ? body.providers : [];
  } catch {
    return [];
  }
}

/** Public: exchange the one-time code for a session. Throws on failure. */
export async function exchangeSsoCode(code: string): Promise<SsoExchangeResponse> {
  const res = await fetch(`${API_BASE}/auth/sso/exchange`, {
    method: "POST",
    // The code only works with the browser-binding cookie set at callback.
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code }),
  });
  if (!res.ok) throw new Error(`exchange failed (${res.status})`);
  const body = (await res.json()) as SsoExchangeResponse;
  if (!body.access_token || !body.refresh_token) throw new Error("exchange returned no session");
  return body;
}

/** Public: the Microsoft account this browser would link (cookie-bound), or null. */
export async function getSsoLinkIntent(): Promise<SsoLinkIntent | null> {
  try {
    const res = await fetch(`${API_BASE}/auth/sso/link-intent`, { credentials: "include" });
    if (!res.ok) return null;
    const body = (await res.json()) as Partial<SsoLinkIntent>;
    return typeof body.email === "string" && body.email
      ? { provider_name: body.provider_name || "Microsoft", email: body.email }
      : null;
  } catch {
    return null;
  }
}

/** Public: drop the pending link (user chose not to link). Best effort. */
export async function discardSsoLinkIntent(): Promise<void> {
  try {
    await fetch(`${API_BASE}/auth/sso/link-intent`, { method: "DELETE", credentials: "include" });
  } catch {
    /* best effort */
  }
}

export const listSsoProviders = () =>
  fetchApi<{ providers: SsoProvider[] }>(`${ADMIN}/providers`);

export const createSsoProvider = (input: SsoProviderInput) =>
  fetchApi<SsoProvider>(`${ADMIN}/providers`, { method: "POST", body: JSON.stringify(input) });

export const updateSsoProvider = (id: string, input: SsoProviderInput) =>
  fetchApi<SsoProvider>(`${ADMIN}/providers/${id}`, { method: "PATCH", body: JSON.stringify(input) });

export const deleteSsoProvider = (id: string) =>
  fetchApi<unknown>(`${ADMIN}/providers/${id}`, { method: "DELETE" });

export const testSsoProvider = (id: string) =>
  fetchApi<SsoTestResult>(`${ADMIN}/providers/${id}/test`, { method: "POST" });

export const listSsoMappings = (providerId: string) =>
  fetchApi<{ mappings: SsoMapping[] }>(`${ADMIN}/providers/${providerId}/mappings`);

export const createSsoMapping = (providerId: string, claim_value: string, group_id: string) =>
  fetchApi<SsoMapping>(`${ADMIN}/providers/${providerId}/mappings`, {
    method: "POST",
    body: JSON.stringify({ claim_value, group_id }),
  });

export const deleteSsoMapping = (providerId: string, mappingId: string) =>
  fetchApi<unknown>(`${ADMIN}/providers/${providerId}/mappings/${mappingId}`, { method: "DELETE" });

export const getUserSsoIdentities = (userId: string) =>
  fetchApi<SsoUserIdentities>(`${ADMIN}/users/${userId}/identities`);

export const addExpectedSsoLink = (userId: string, provider_id: string) =>
  fetchApi<unknown>(`${ADMIN}/users/${userId}/expected-link`, {
    method: "POST",
    body: JSON.stringify({ provider_id }),
  });

export const removeExpectedSsoLink = (userId: string, providerId: string) =>
  fetchApi<unknown>(
    `${ADMIN}/users/${userId}/expected-link?provider_id=${encodeURIComponent(providerId)}`,
    { method: "DELETE" },
  );

export const unlinkUserSsoIdentity = (userId: string, providerId: string) =>
  fetchApi<unknown>(`${ADMIN}/users/${userId}/identities/${providerId}`, { method: "DELETE" });

export const takeOverMembership = (user_id: string, group_id: string) =>
  fetchApi<unknown>(`${ADMIN}/memberships/take-over`, {
    method: "POST",
    body: JSON.stringify({ user_id, group_id }),
  });

export const listMySsoIdentities = () =>
  fetchApi<{ identities: SsoIdentity[] }>("/auth/sso/me/identities");

export const unlinkMySsoIdentity = (providerId: string) =>
  fetchApi<unknown>(`/auth/sso/me/identities/${providerId}`, { method: "DELETE" });
