-- Foundry Runtimes v1.3: Application type schema (spec 1f94d8b3 D5/D7/D9).
--
-- Idempotent; applied by hand against the live App DB (compute schema),
-- mirroring the columns added to 18-compute-schema.sql. Safe to re-run.
--
--   kubectl exec -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 -f - < application_type.sql
--
-- Adds Application-type fields to compute_workspaces (NULL for development
-- Runtimes) + a global-unique subdomain index.

SET search_path TO compute, public;

ALTER TABLE compute_workspaces
    ADD COLUMN IF NOT EXISTS subdomain VARCHAR(63),
    ADD COLUMN IF NOT EXISTS app_command TEXT,
    ADD COLUMN IF NOT EXISTS app_port INTEGER,
    ADD COLUMN IF NOT EXISTS app_health_path VARCHAR(512),
    ADD COLUMN IF NOT EXISTS access_tier VARCHAR(20) NOT NULL DEFAULT 'workspace',
    ADD COLUMN IF NOT EXISTS config_source VARCHAR(20);

DO $$ BEGIN
    ALTER TABLE compute_workspaces
        ADD CONSTRAINT valid_access_tier
        CHECK (access_tier IN ('private','workspace','authenticated','public'));
EXCEPTION WHEN duplicate_object THEN null; END $$;

DO $$ BEGIN
    ALTER TABLE compute_workspaces
        ADD CONSTRAINT valid_subdomain
        CHECK (subdomain IS NULL OR subdomain ~ '^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$');
EXCEPTION WHEN duplicate_object THEN null; END $$;

DO $$ BEGIN
    ALTER TABLE compute_workspaces
        ADD CONSTRAINT valid_config_source
        CHECK (config_source IS NULL OR config_source IN ('foundry_yaml','panel','container'));
EXCEPTION WHEN duplicate_object THEN null; END $$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_compute_workspaces_subdomain
    ON compute_workspaces(subdomain) WHERE subdomain IS NOT NULL;
