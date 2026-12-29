-- ============================================================================
-- Sign-in for the MCP servers (OAuth 2.1) — spec docs/specs/mcp-sign-in.md, CAT-354
-- ============================================================================
-- Catalyst as authorization server: resources (the MCP servers), clients,
-- grants (consent), authorization codes and tokens. Codes and tokens are
-- stored only as SHA-256 hashes; nothing here can be turned back into one.
--
-- Every name is schema-qualified: supabase-db's search_path is "auth, public" and
-- GoTrue owns tables with similar names, so bare names can hit GoTrue's tables.
--
-- Idempotent. Fresh-install copy of migrations/add_mcp_sign_in.sql (keep identical below this header).
-- Apply: psql -U supabase -d supabase < docker/supabase/migrations/add_mcp_sign_in.sql
-- ============================================================================

-- Audit event types (details JSONB carries ids and codes only: never a token,
-- a code or a secret).
ALTER TYPE public.audit_event_type ADD VALUE IF NOT EXISTS 'oauth_client_registered';
ALTER TYPE public.audit_event_type ADD VALUE IF NOT EXISTS 'oauth_client_changed';
ALTER TYPE public.audit_event_type ADD VALUE IF NOT EXISTS 'oauth_resource_changed';
ALTER TYPE public.audit_event_type ADD VALUE IF NOT EXISTS 'oauth_consent_granted';
ALTER TYPE public.audit_event_type ADD VALUE IF NOT EXISTS 'oauth_consent_denied';
ALTER TYPE public.audit_event_type ADD VALUE IF NOT EXISTS 'oauth_token_issued';
ALTER TYPE public.audit_event_type ADD VALUE IF NOT EXISTS 'oauth_token_refreshed';
ALTER TYPE public.audit_event_type ADD VALUE IF NOT EXISTS 'oauth_access_revoked';
ALTER TYPE public.audit_event_type ADD VALUE IF NOT EXISTS 'oauth_request_refused';

-- Resources: the MCP servers a token can be issued for. `resource` is the
-- server's public address and becomes the token's audience, compared exactly.
-- `service_account_id` is the server's own credential, the only one allowed to
-- exchange a token issued for this resource (D2).
CREATE TABLE IF NOT EXISTS public.oauth_resources (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    slug VARCHAR(40) NOT NULL UNIQUE,
    resource TEXT NOT NULL UNIQUE,
    display_name VARCHAR(100) NOT NULL,
    scopes TEXT[] NOT NULL DEFAULT '{read,write}',
    service_account_id UUID REFERENCES public.service_accounts(id) ON DELETE SET NULL,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    created_by UUID REFERENCES public.users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT oauth_resources_slug_check CHECK (slug ~ '^[a-z][a-z0-9-]{1,39}$'),
    CONSTRAINT oauth_resources_resource_check
        CHECK (resource ~ '^https?://[^#[:space:]]+$' AND char_length(resource) <= 2048),
    CONSTRAINT oauth_resources_scopes_check CHECK (cardinality(scopes) >= 1)
);
CREATE INDEX IF NOT EXISTS idx_oauth_resources_service_account_id
    ON public.oauth_resources(service_account_id);

DROP TRIGGER IF EXISTS trigger_oauth_resources_updated_at ON public.oauth_resources;
CREATE TRIGGER trigger_oauth_resources_updated_at
    BEFORE UPDATE ON public.oauth_resources
    FOR EACH ROW EXECUTE FUNCTION public.update_updated_at_column();

-- Clients. `client_id` is what the client presents: the https address of its
-- metadata document (kind metadata_document; `metadata` and the two metadata_*
-- columns cache the fetched document), or an id Catalyst generated
-- (pre_registered by an administrator, dynamic by /oauth/register).
-- All clients are public: no client secret is stored. PKCE is mandatory.
CREATE TABLE IF NOT EXISTS public.oauth_clients (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id TEXT NOT NULL UNIQUE,
    kind VARCHAR(20) NOT NULL,
    client_name VARCHAR(200),
    client_uri TEXT,
    redirect_uris TEXT[] NOT NULL DEFAULT '{}',
    metadata JSONB,
    metadata_fetched_at TIMESTAMPTZ,
    metadata_expires_at TIMESTAMPTZ,
    blocked BOOLEAN NOT NULL DEFAULT FALSE,
    blocked_at TIMESTAMPTZ,
    blocked_by UUID REFERENCES public.users(id) ON DELETE SET NULL,
    created_by UUID REFERENCES public.users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_used_at TIMESTAMPTZ,
    CONSTRAINT oauth_clients_kind_check CHECK (kind IN ('metadata_document', 'pre_registered', 'dynamic')),
    CONSTRAINT oauth_clients_client_id_check CHECK (char_length(client_id) BETWEEN 8 AND 2048)
);

DROP TRIGGER IF EXISTS trigger_oauth_clients_updated_at ON public.oauth_clients;
CREATE TRIGGER trigger_oauth_clients_updated_at
    BEFORE UPDATE ON public.oauth_clients
    FOR EACH ROW EXECUTE FUNCTION public.update_updated_at_column();

-- Grants: one person's consent for one client to reach one resource, and the
-- connection shown under "Connected applications". `expires_at` is the hard
-- limit (D6, 90 days from consent); a grant is live while it is neither
-- revoked nor past it. At most one live row per person, client and resource.
CREATE TABLE IF NOT EXISTS public.oauth_grants (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    oauth_client_id UUID NOT NULL REFERENCES public.oauth_clients(id) ON DELETE CASCADE,
    resource TEXT NOT NULL,
    scope TEXT[] NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    consented_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_used_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    revoked_reason VARCHAR(40),
    revoked_by UUID REFERENCES public.users(id) ON DELETE SET NULL,
    CONSTRAINT oauth_grants_scope_check CHECK (cardinality(scope) >= 1)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_oauth_grants_live
    ON public.oauth_grants (user_id, oauth_client_id, resource) WHERE revoked_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_oauth_grants_oauth_client_id ON public.oauth_grants(oauth_client_id);

-- Authorization codes: single use, 60 seconds, PKCE S256 only. Only the
-- SHA-256 of the code is stored. `family_id` names the token family the code
-- starts, so a replayed code can end the tokens it produced.
CREATE TABLE IF NOT EXISTS public.oauth_authorization_codes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code_hash CHAR(64) NOT NULL UNIQUE,
    grant_id UUID NOT NULL REFERENCES public.oauth_grants(id) ON DELETE CASCADE,
    family_id UUID NOT NULL,
    redirect_uri TEXT NOT NULL,
    scope TEXT[] NOT NULL,
    code_challenge VARCHAR(128) NOT NULL,
    code_challenge_method VARCHAR(10) NOT NULL DEFAULT 'S256',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ,
    CONSTRAINT oauth_authorization_codes_method_check CHECK (code_challenge_method = 'S256'),
    CONSTRAINT oauth_authorization_codes_hash_check CHECK (code_hash ~ '^[0-9a-f]{64}$')
);
CREATE INDEX IF NOT EXISTS idx_oauth_authorization_codes_grant_id
    ON public.oauth_authorization_codes(grant_id);
CREATE INDEX IF NOT EXISTS idx_oauth_authorization_codes_expires_at
    ON public.oauth_authorization_codes(expires_at);

-- Tokens: opaque, stored only as SHA-256. kind access (1 hour), refresh
-- (rotating: `consumed_at` is set when it is exchanged, and presenting a
-- consumed one ends the grant) or internal (about five minutes, minted by the
-- token exchange for an MCP server, `parent_id` = the access token it stands
-- for). A token is live only while its grant is.
CREATE TABLE IF NOT EXISTS public.oauth_tokens (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    token_hash CHAR(64) NOT NULL UNIQUE,
    kind VARCHAR(10) NOT NULL,
    grant_id UUID NOT NULL REFERENCES public.oauth_grants(id) ON DELETE CASCADE,
    family_id UUID NOT NULL,
    parent_id UUID REFERENCES public.oauth_tokens(id) ON DELETE CASCADE,
    scope TEXT[] NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    CONSTRAINT oauth_tokens_kind_check CHECK (kind IN ('access', 'refresh', 'internal')),
    CONSTRAINT oauth_tokens_hash_check CHECK (token_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT oauth_tokens_internal_parent_check CHECK (kind <> 'internal' OR parent_id IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_oauth_tokens_grant_id ON public.oauth_tokens(grant_id);
CREATE INDEX IF NOT EXISTS idx_oauth_tokens_family_id ON public.oauth_tokens(family_id);
CREATE INDEX IF NOT EXISTS idx_oauth_tokens_parent_id ON public.oauth_tokens(parent_id) WHERE parent_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_oauth_tokens_expires_at ON public.oauth_tokens(expires_at);

-- Administrator settings (CAT-355). Seeded once: a re-run never overwrites what
-- an administrator has set.
--   mcp_sign_in_enabled               the off switch; keys keep working when it is off
--   mcp_dynamic_registration_enabled  RFC 7591 /oauth/register (D3), off by default
--   mcp_sign_in_refresh_days          D6: a connection unused for this long ends
--   mcp_sign_in_max_days              D6: a connection never outlives this
INSERT INTO public.feature_flags (flag_key, enabled, description) VALUES
    ('mcp_sign_in_enabled', TRUE, 'Sign-in (OAuth 2.1) for the MCP servers. Off: discovery, authorization and tokens refuse; API keys keep working'),
    ('mcp_dynamic_registration_enabled', FALSE, 'Let MCP clients register themselves at /oauth/register (deprecated in MCP 2026-07-28; client metadata documents need no switch)')
ON CONFLICT (flag_key) DO NOTHING;

INSERT INTO public.app_config (config_key, config_value, environment, description) VALUES
    ('mcp_sign_in_refresh_days', '30', 'production', 'MCP sign-in: days a connection may go unused before it ends (sliding)'),
    ('mcp_sign_in_max_days', '90', 'production', 'MCP sign-in: days after which a connection ends whatever its use (hard limit)')
ON CONFLICT (config_key, environment) DO NOTHING;
