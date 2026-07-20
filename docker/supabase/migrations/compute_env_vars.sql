-- Hierarchical environment variables & secrets (WS spec 2e20b90c).
--
-- Admin-managed env vars/secrets at three levels (platform -> workspace ->
-- project) that resolve by inheritance and inject into every
-- compute-provisioned container at spin-up. Secret material is
-- envelope-encrypted (AES-256-GCM) in compute.compute_env_var_secrets and
-- NEVER stored in compute.compute_env_vars.value.
--
-- Idempotent; safe to re-run on an existing cluster. Fully-qualified names
-- (post schema-split) — mirror docker/supabase/init/18-compute-schema.sql.

BEGIN;

SET search_path TO compute, public;

DO $$ BEGIN
    CREATE TYPE compute.env_scope_level AS ENUM ('platform', 'workspace', 'project');
EXCEPTION WHEN duplicate_object THEN null; END $$;

DO $$ BEGIN
    CREATE TYPE compute.env_var_type AS ENUM ('plain', 'secret');
EXCEPTION WHEN duplicate_object THEN null; END $$;

CREATE TABLE IF NOT EXISTS compute.compute_env_var_secrets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ciphertext TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

DROP TRIGGER IF EXISTS trigger_compute_env_var_secrets_updated_at ON compute.compute_env_var_secrets;
CREATE TRIGGER trigger_compute_env_var_secrets_updated_at
    BEFORE UPDATE ON compute.compute_env_var_secrets
    FOR EACH ROW
    EXECUTE FUNCTION public.update_updated_at_column();

CREATE TABLE IF NOT EXISTS compute.compute_env_vars (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    scope_level compute.env_scope_level NOT NULL,
    scope_ref VARCHAR(512),
    key VARCHAR(128) NOT NULL,
    type compute.env_var_type NOT NULL DEFAULT 'plain',
    value TEXT,
    secret_ref UUID REFERENCES compute.compute_env_var_secrets(id) ON DELETE RESTRICT,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    description TEXT,
    created_by UUID REFERENCES public.users(id) ON DELETE SET NULL,
    updated_by UUID REFERENCES public.users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT valid_env_key CHECK (key ~ '^[A-Za-z_][A-Za-z0-9_]*$'),
    CONSTRAINT env_scope_ref_shape CHECK (
        (scope_level = 'platform' AND scope_ref IS NULL)
        OR (scope_level IN ('workspace', 'project') AND scope_ref IS NOT NULL)
    ),
    CONSTRAINT env_type_shape CHECK (
        (type = 'plain' AND secret_ref IS NULL)
        OR (type = 'secret' AND value IS NULL AND secret_ref IS NOT NULL)
    )
);

DROP TRIGGER IF EXISTS trigger_compute_env_vars_updated_at ON compute.compute_env_vars;
CREATE TRIGGER trigger_compute_env_vars_updated_at
    BEFORE UPDATE ON compute.compute_env_vars
    FOR EACH ROW
    EXECUTE FUNCTION public.update_updated_at_column();

CREATE UNIQUE INDEX IF NOT EXISTS uq_compute_env_vars_scope_key
    ON compute.compute_env_vars (scope_level, COALESCE(scope_ref, ''), key);

CREATE INDEX IF NOT EXISTS idx_compute_env_vars_scope
    ON compute.compute_env_vars (scope_level, scope_ref);

GRANT USAGE ON SCHEMA compute TO supabase;
GRANT ALL ON compute.compute_env_vars TO supabase;
GRANT ALL ON compute.compute_env_var_secrets TO supabase;

COMMIT;
