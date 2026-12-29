-- ============================================================================
-- Entra ID single sign-on (OIDC) — spec docs/specs/entra-sso-oidc.md, CAT-297
-- ============================================================================
-- Providers, identities (keyed on Entra oid, never email), app-role -> GBAC
-- group mappings, admin-expected links, and per-GoTrue-session SSO context.
-- Catalyst stores no Entra access, refresh or ID tokens.
--
-- Every name is schema-qualified: supabase-db's search_path is "auth, public" and
-- GoTrue owns auth.users and auth.sso_providers, so bare names hit GoTrue's tables.
--
-- Idempotent. Fresh-install copy of migrations/add_entra_sso.sql (keep identical below this header).
-- Apply: psql -U supabase -d supabase < docker/supabase/migrations/add_entra_sso.sql
-- ============================================================================

-- Audit event types (details JSONB carries the specifics; ids and codes only).
ALTER TYPE public.audit_event_type ADD VALUE IF NOT EXISTS 'sso_provider_changed';
ALTER TYPE public.audit_event_type ADD VALUE IF NOT EXISTS 'sso_mapping_changed';
ALTER TYPE public.audit_event_type ADD VALUE IF NOT EXISTS 'sso_link_changed';
ALTER TYPE public.audit_event_type ADD VALUE IF NOT EXISTS 'sso_membership_changed';
ALTER TYPE public.audit_event_type ADD VALUE IF NOT EXISTS 'sso_session_revoked';

-- Users: SSO-only marker and the permanent break-glass account (C6, C8).
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS is_idp_managed BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS setup_super_admin BOOLEAN NOT NULL DEFAULT FALSE;
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_setup_super_admin
    ON public.users (setup_super_admin) WHERE setup_super_admin;

-- Backfill: the earliest super admin is the setup super admin.
UPDATE public.users SET setup_super_admin = TRUE
WHERE id = (SELECT id FROM public.users WHERE is_super_admin ORDER BY created_at, id LIMIT 1)
  AND NOT EXISTS (SELECT 1 FROM public.users WHERE setup_super_admin);

-- Memberships created by a mapping: added_via = 'idp:<provider uuid>' (C7).
ALTER TABLE public.user_groups ADD COLUMN IF NOT EXISTS added_via TEXT;
DO $$ BEGIN
    ALTER TABLE public.user_groups ADD CONSTRAINT user_groups_added_via_check
        CHECK (added_via IS NULL OR added_via ~ '^idp:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$');
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

CREATE TABLE IF NOT EXISTS public.sso_providers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    slug VARCHAR(40) NOT NULL UNIQUE,
    display_name VARCHAR(100) NOT NULL,
    kind VARCHAR(20) NOT NULL DEFAULT 'entra',
    tenant_id UUID NOT NULL,
    client_id VARCHAR(255) NOT NULL,
    client_secret_enc TEXT,                    -- NULL when managed_by = 'secret'
    access_claim VARCHAR(10) NOT NULL DEFAULT 'roles',
    require_mfa BOOLEAN NOT NULL DEFAULT FALSE,     -- C9
    acrs_value VARCHAR(20) NOT NULL DEFAULT 'c1',
    allowed_email_domains TEXT[] NOT NULL DEFAULT '{}',
    jit_provisioning BOOLEAN NOT NULL DEFAULT TRUE,
    max_session_hours INTEGER DEFAULT 12,           -- C10; NULL = no cap
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    managed_by VARCHAR(10) NOT NULL DEFAULT 'console',
    created_by UUID REFERENCES public.users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT sso_providers_slug_check CHECK (slug ~ '^[a-z][a-z0-9-]{1,39}$'),
    CONSTRAINT sso_providers_kind_check CHECK (kind IN ('entra')),
    CONSTRAINT sso_providers_access_claim_check CHECK (access_claim IN ('roles', 'groups')),
    CONSTRAINT sso_providers_managed_by_check CHECK (managed_by IN ('console', 'secret')),
    CONSTRAINT sso_providers_secret_check CHECK (managed_by = 'secret' OR client_secret_enc IS NOT NULL),
    CONSTRAINT sso_providers_max_hours_check CHECK (max_session_hours IS NULL OR max_session_hours BETWEEN 1 AND 720)
);

DROP TRIGGER IF EXISTS trigger_sso_providers_updated_at ON public.sso_providers;
CREATE TRIGGER trigger_sso_providers_updated_at
    BEFORE UPDATE ON public.sso_providers
    FOR EACH ROW EXECUTE FUNCTION public.update_updated_at_column();

-- Identity = (provider, Entra oid). Email is never the key (nOAuth).
CREATE TABLE IF NOT EXISTS public.sso_identities (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider_id UUID NOT NULL REFERENCES public.sso_providers(id) ON DELETE RESTRICT,
    subject VARCHAR(255) NOT NULL,
    tenant_id UUID NOT NULL,
    user_id UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    linked_via VARCHAR(20) NOT NULL,
    email_at_link VARCHAR(255),
    linked_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_sign_in_at TIMESTAMPTZ,
    CONSTRAINT sso_identities_linked_via_check CHECK (linked_via IN ('jit', 'local_proof', 'admin_expected')),
    CONSTRAINT sso_identities_subject_unique UNIQUE (provider_id, subject),
    CONSTRAINT sso_identities_user_unique UNIQUE (provider_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_sso_identities_user_id ON public.sso_identities(user_id);

CREATE TABLE IF NOT EXISTS public.sso_access_mappings (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider_id UUID NOT NULL REFERENCES public.sso_providers(id) ON DELETE CASCADE,
    claim_value VARCHAR(255) NOT NULL,
    group_id UUID NOT NULL REFERENCES public.groups(id) ON DELETE CASCADE,
    created_by UUID REFERENCES public.users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT sso_access_mappings_unique UNIQUE (provider_id, claim_value, group_id)
);
CREATE INDEX IF NOT EXISTS idx_sso_access_mappings_group_id ON public.sso_access_mappings(group_id);

-- Admin-expected link (migrations): single use, 14-day expiry.
CREATE TABLE IF NOT EXISTS public.sso_expected_links (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider_id UUID NOT NULL REFERENCES public.sso_providers(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    created_by UUID REFERENCES public.users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '14 days'),
    consumed_at TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_sso_expected_links_open
    ON public.sso_expected_links (provider_id, user_id) WHERE consumed_at IS NULL;

-- SSO context of a GoTrue session (keyed by the JWT's session_id claim).
CREATE TABLE IF NOT EXISTS public.sso_sessions (
    gotrue_session_id UUID PRIMARY KEY,
    provider_id UUID NOT NULL REFERENCES public.sso_providers(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    mfa_satisfied BOOLEAN NOT NULL DEFAULT FALSE,
    acrs TEXT[] NOT NULL DEFAULT '{}',
    amr TEXT[] NOT NULL DEFAULT '{}',
    auth_time TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ                      -- NULL = no cap
);
CREATE INDEX IF NOT EXISTS idx_sso_sessions_user_id ON public.sso_sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sso_sessions_provider_id ON public.sso_sessions(provider_id);
