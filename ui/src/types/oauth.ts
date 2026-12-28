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
