/**
 * Pure helpers for Entra SSO: browser error-code mapping, returnTo allowlist,
 * start-URL building and API error parsing. No React / DOM dependencies.
 */

import type { SsoApiError } from "@/types/sso";

export const SSO_GENERIC_ERROR =
  "Single sign-on failed. Please try again or sign in with your password.";

const SSO_ERROR_MESSAGES: Record<string, string> = {
  state_invalid: "Your sign-in attempt expired or was interrupted. Please try again.",
  token_invalid: "We couldn't verify your Microsoft sign-in. Please try again.",
  tenant_mismatch: "That Microsoft account belongs to a different organization than the one configured.",
  not_allowed:
    "Your account isn't set up to sign in here. Ask an administrator for access.",
  link_unavailable:
    "A Catalyst account with this address already exists, but it isn't linked to your Microsoft account yet. " +
    "Ask an administrator to link it.",
  mfa_missing: "Your organization requires multi-factor authentication for this app. Complete MFA and try again.",
  deactivated: "This account has been deactivated. Contact an administrator.",
  groups_overage:
    "Your Microsoft account belongs to too many groups to be read at sign-in. Ask an administrator for help.",
  provider_unavailable: "Microsoft sign-in is temporarily unavailable. Please try again shortly.",
  sso_disabled: "Single sign-on is currently disabled.",
};

/** Map an `sso_error` query value to friendly text. Never echoes the input. */
export function ssoErrorMessage(code: string | null | undefined): string | null {
  if (code === null || code === undefined || code === "") return null;
  return Object.prototype.hasOwnProperty.call(SSO_ERROR_MESSAGES, code)
    ? SSO_ERROR_MESSAGES[code]
    : SSO_GENERIC_ERROR;
}

/** Banner text for a pending link, naming exactly which Microsoft account. */
export function ssoLinkBanner(intent: { provider_name: string; email: string }): string {
  return (
    `An account with this address already exists. To link your ${intent.provider_name} account ` +
    `${intent.email}, sign in with your Catalyst password and confirm below.`
  );
}

export const SSO_ALLOWED_RETURN_HOSTS: readonly string[] = [
  "catalyst.atom.splittingatom.io",
  "foundry.atom.splittingatom.io",
];

const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1"]);

function currentHostname(): string {
  return typeof window !== "undefined" ? window.location.hostname.toLowerCase() : "";
}

/**
 * Validate a post-login destination. Returns a same-origin path ("/x") or an
 * absolute https URL on an allowlisted host. Plain http and localhost targets
 * are allowed only while the app itself runs on localhost (dev), matching the
 * API's rule. Anything else becomes "/".
 */
export function safeReturnTo(
  raw: string | null | undefined,
  hostname: string = currentHostname(),
): string {
  if (!raw) return "/";
  // Same-origin relative path: must start with a single "/" (no "//", "/\").
  if (raw.startsWith("/")) {
    return raw.startsWith("//") || raw.startsWith("/\\") || /[\u0000-\u001f\\]/.test(raw)
      ? "/"
      : raw;
  }
  try {
    const url = new URL(raw);
    if (url.username || url.password) return "/";
    const host = url.hostname.toLowerCase();
    const dev = LOCAL_HOSTS.has(hostname.toLowerCase());
    if (url.protocol === "https:" && SSO_ALLOWED_RETURN_HOSTS.includes(host)) return url.toString();
    if (dev && LOCAL_HOSTS.has(host) && (url.protocol === "http:" || url.protocol === "https:")) {
      return url.toString();
    }
    return "/";
  } catch {
    return "/";
  }
}

export function isAbsoluteUrl(target: string): boolean {
  return /^https?:\/\//i.test(target);
}

/** Full-navigation URL that starts the SSO flow for a provider. */
export function buildSsoStartUrl(apiBase: string, slug: string, returnTo: string | null): string {
  const target = safeReturnTo(returnTo);
  return `${apiBase}/auth/sso/start/${encodeURIComponent(slug)}?returnTo=${encodeURIComponent(target)}`;
}

/** Parse the raw error text fetchApi returns into a code + message. */
export function parseApiError(raw: string | undefined): SsoApiError {
  if (!raw) return { code: null, message: "Request failed" };
  try {
    const parsed = JSON.parse(raw) as { detail?: unknown };
    const detail = parsed.detail;
    if (typeof detail === "string") return { code: null, message: detail };
    if (detail && typeof detail === "object") {
      const d = detail as { code?: unknown; message?: unknown };
      return {
        code: typeof d.code === "string" ? d.code : null,
        message: typeof d.message === "string" ? d.message : "Request failed",
      };
    }
  } catch {
    /* not JSON */
  }
  return { code: null, message: raw };
}

const ADMIN_ERROR_MESSAGES: Record<string, string> = {
  mapping_escalation:
    "This group grants user-management rights and can't be mapped from Entra.",
  managed_by_secret: "This provider is managed by a Kubernetes Secret; only enabling and mappings can be changed here.",
  identity_settings_locked: "Tenant can't be changed while Microsoft identities are linked to this provider.",
  identities_linked: "Unlink all Microsoft identities before deleting this provider.",
  encryption_key_missing: "The server has no SSO encryption key configured; console-managed providers can't be created.",
  only_sign_in_method: "This is the user's only sign-in method, so it can't be removed.",
  managed_membership: "This membership is managed by Entra. Use Take over first.",
  break_glass_account: "The break-glass account must stay local and can't be linked to Microsoft.",
};

/** Friendly text for an admin API error, preferring a known code mapping. */
export function adminErrorMessage(raw: string | undefined): string {
  const { code, message } = parseApiError(raw);
  if (code && Object.prototype.hasOwnProperty.call(ADMIN_ERROR_MESSAGES, code)) {
    return ADMIN_ERROR_MESSAGES[code];
  }
  return message;
}

const GUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export function isGuid(value: string): boolean {
  return GUID_RE.test(value.trim());
}
