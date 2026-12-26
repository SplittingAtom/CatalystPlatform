/** Types for Entra ID single sign-on (see docs/specs/entra-sso-oidc.md). */

export interface SsoPublicProvider {
  slug: string;
  display_name: string;
}

export interface SsoProvider {
  id: string;
  slug: string;
  display_name: string;
  tenant_id: string;
  client_id: string;
  client_secret_set: boolean;
  access_claim: string | null;
  require_mfa: boolean;
  acrs_value: string | null;
  allowed_email_domains: string[];
  jit_provisioning: boolean;
  max_session_hours: number | null;
  enabled: boolean;
  managed_by: "console" | "secret";
  redirect_uri: string;
  linked_identities: number;
}

/** Body for create (secret required) and patch (all optional, secret write-only). */
export interface SsoProviderInput {
  slug?: string;
  display_name?: string;
  tenant_id?: string;
  client_id?: string;
  client_secret?: string;
  access_claim?: string | null;
  require_mfa?: boolean;
  acrs_value?: string | null;
  allowed_email_domains?: string[];
  jit_provisioning?: boolean;
  max_session_hours?: number | null;
  enabled?: boolean;
}

export interface SsoTestResult {
  ok: boolean;
  code?: string;
  message?: string;
}

export interface SsoMapping {
  id: string;
  claim_value: string;
  group_id: string;
  group_name?: string | null;
}

export interface SsoIdentity {
  provider_id: string;
  provider_name: string;
  linked_via: string;
  linked_at: string;
  last_sign_in_at: string | null;
}

export interface SsoExpectedLink {
  provider_id: string;
  expires_at: string;
}

export interface SsoUserIdentities {
  identities: SsoIdentity[];
  expected_links: SsoExpectedLink[];
  is_idp_managed: boolean;
  setup_super_admin: boolean;
}

/** GET /auth/sso/link-intent: the Microsoft account a password sign-in would link. */
export interface SsoLinkIntent {
  provider_name: string;
  email: string;
}

export interface SsoExchangeResponse {
  access_token: string;
  refresh_token: string;
  return_to?: string;
}

/** Parsed API error: backend sends `{"detail":{"code","message"}}` or `{"detail":"text"}`. */
export interface SsoApiError {
  code: string | null;
  message: string;
}
