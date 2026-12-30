/**
 * Connected applications (MCP sign-in): how a connection is named and
 * described in the Settings and administration lists.
 *
 * Same rule as the consent page: an application is identified by the address
 * Catalyst verified, never by a name it merely claims. A claimed name is
 * shown second and labelled as the application's own.
 */

import { clientIdentity } from "./oauth-consent";
import { parseApiError } from "./sso";
import type { OAuthConnection } from "@/types/oauth";

export interface ConnectionLabel {
  /** The verified host, or a statement that there is none. */
  heading: string;
  /** What the application calls itself, if anything. */
  claimedName: string | null;
  trust: "verified" | "administrator" | "unverified";
}

export function connectionLabel(client: {
  name?: string | null;
  client_name?: string | null;
  kind: string;
  client_id: string;
  verified_host: string | null;
}): ConnectionLabel {
  const identity = clientIdentity({
    client: {
      name: client.name ?? client.client_name ?? null,
      kind: client.kind,
      client_id: client.client_id,
      verified_host: client.verified_host,
      client_uri: null,
      first_seen_at: null,
    },
  });
  return { heading: identity.heading, claimedName: identity.claimedName, trust: identity.trust };
}

/** "Read" or "Read and write". Unknown scopes are shown as issued. */
export function accessLabel(scope: readonly string[]): string {
  const set = new Set(scope);
  const known = set.has("write") ? "Read and write" : set.has("read") ? "Read" : "";
  const other = [...set].filter((s) => s !== "read" && s !== "write").sort();
  return [known, ...other].filter(Boolean).join(", ") || "None";
}

/** "Never", "Today", "Yesterday", "5 days ago", or the date once it is over a month. */
export function lastUsedLabel(lastUsedAt: string | null, now: Date = new Date()): string {
  if (!lastUsedAt) return "Never";
  const then = new Date(lastUsedAt);
  if (Number.isNaN(then.getTime())) return "Unknown";
  const day = (d: Date) => Date.UTC(d.getFullYear(), d.getMonth(), d.getDate());
  const days = Math.round((day(now) - day(then)) / 86_400_000);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days <= 30) return `${days} days ago`;
  return then.toLocaleDateString();
}

const MESSAGES: Record<string, string> = {
  not_found: "That is no longer there. The list has been refreshed.",
  rate_limited: "Too many requests. Wait a moment and try again.",
  session_required: "Sign in to the console to do this.",
  not_authenticated: "Sign in to the console to do this.",
  invalid_lifetimes: "Lifetimes are whole days from 1 to 365, and the idle limit cannot be longer than the overall limit.",
};
export const CONNECTIONS_GENERIC_ERROR = "That did not work. Please try again.";

/** A message for the person. Never the raw response body. */
export function connectionsError(raw: string | undefined): string {
  const { code } = parseApiError(raw);
  if (code && Object.prototype.hasOwnProperty.call(MESSAGES, code)) return MESSAGES[code];
  return CONNECTIONS_GENERIC_ERROR;
}

/** Why a lifetime pair cannot be saved, or null when it can. */
export function lifetimeProblem(refreshDays: number, maxDays: number, limit = 365): string | null {
  for (const value of [refreshDays, maxDays]) {
    if (!Number.isInteger(value) || value < 1 || value > limit) return `Use whole days from 1 to ${limit}.`;
  }
  if (refreshDays > maxDays) return "The idle limit cannot be longer than the overall limit.";
  return null;
}

/** What turning a switch off will stop, for the confirmation. */
export function switchOffWarning(kind: "mcp" | "web", connections: readonly OAuthConnection[]): string {
  const affected = connections.filter((c) => (c.resource.kind ?? "mcp") === kind);
  const restored = "Turning it back on restores the connections.";
  if (kind === "web") {
    const names = [...new Set(affected.map((c) => c.resource.name))].sort();
    const people = new Set(affected.map((c) => c.user?.id ?? c.id)).size;
    const who = `${people} ${people === 1 ? "person" : "people"} signed in${names.length ? ` to ${names.join(", ")}` : ""}`;
    return `${who} will be refused within about a minute, and nobody can sign in to a web application through Catalyst. MCP sign-in and API keys keep working. ${restored}`;
  }
  const n = affected.length;
  return `${n} connected application${n === 1 ? "" : "s"} will stop working within half a minute. Web applications and API keys keep working. ${restored}`;
}

/** Connections grouped under the application they belong to, for the admin list. */
export function connectionsByClient(connections: readonly OAuthConnection[]): Map<string, OAuthConnection[]> {
  const out = new Map<string, OAuthConnection[]>();
  for (const c of connections) out.set(c.client.id, [...(out.get(c.client.id) ?? []), c]);
  return out;
}
