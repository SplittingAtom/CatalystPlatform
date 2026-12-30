/** MCP sign-in (OAuth 2.1): what GET /oauth/consent/{request} answers. */

export type OAuthClientKind = "metadata_document" | "pre_registered" | "dynamic";

export interface OAuthConsentClient {
  /** The name the application gives itself. A claim, not an identity. */
  name: string | null;
  kind: OAuthClientKind | string;
  client_id: string;
  /**
   * Host of the address the application's metadata document was fetched
   * from. Set only for metadata-document clients: this is what is verified.
   */
  verified_host: string | null;
  client_uri: string | null;
  first_seen_at: string | null;
}

export interface OAuthConsentRequest {
  client: OAuthConsentClient;
  redirect_uri: string;
  redirect_host: string;
  redirect_is_loopback: boolean;
  resource: { name: string; address: string };
  scope: string[];
  already_granted: string[];
  consent_required: boolean;
}

export type OAuthDecision = "approve" | "deny" | "continue";

/** One connected application: GET /oauth/connections and /oauth/admin/connections. */
export interface OAuthConnection {
  id: string;
  client: {
    id: string;
    name: string | null;
    kind: OAuthClientKind | string;
    client_id: string;
    verified_host: string | null;
    blocked: boolean;
  };
  /** `kind` decides which switch governs it: the MCP servers or web applications. */
  resource: { address: string; name: string; kind?: "mcp" | "web" };
  scope: string[];
  connected_at: string | null;
  last_used_at: string | null;
  expires_at: string | null;
  /** Present in the administrator's list only. */
  user?: { id: string; email: string | null };
}

/** An application known to this Catalyst: GET /oauth/admin/clients. */
export interface OAuthAdminClient {
  id: string;
  client_id: string;
  kind: OAuthClientKind | string;
  client_name: string | null;
  verified_host: string | null;
  client_uri: string | null;
  redirect_uris: string[];
  blocked: boolean;
  created_at: string | null;
  last_used_at: string | null;
}

/** The switches and lifetimes: GET/PUT /oauth/admin/settings. */
export interface OAuthSignInSettings {
  /** Sign-in for the MCP servers. */
  enabled: boolean;
  /** Sign-in for web applications such as Hadron. */
  web_enabled: boolean;
  dynamic_registration: boolean;
  refresh_days: number;
  max_days: number;
  limits: { min_days: number; max_days: number };
}
