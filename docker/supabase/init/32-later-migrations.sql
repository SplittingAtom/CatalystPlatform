-- ============================================================================
-- Changes that so far were only in migrations/ (CAT-409)
-- ============================================================================
-- A fresh install runs init/ and nothing else, so it lacked these columns and
-- tables and the queries that use them failed. Each part names its migration.
-- An existing database has them already; everything here is idempotent.
--
-- A new migration needs its counterpart in init/:
-- tests/integration/test_fresh_install_schema_pg.py checks it.
-- ============================================================================

-- add_storage_category.sql ----------------------------------------------------

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
                   WHERE t.typname = 'storage_category' AND n.nspname = 'public') THEN
        CREATE TYPE public.storage_category AS ENUM ('iceberg', 'logs', 'unstructured');
    END IF;
END$$;

ALTER TABLE public.storage_buckets
    ADD COLUMN IF NOT EXISTS category public.storage_category NOT NULL DEFAULT 'iceberg';
CREATE INDEX IF NOT EXISTS idx_storage_buckets_category ON public.storage_buckets(category);
COMMENT ON COLUMN public.storage_buckets.category IS 'Storage category: iceberg (table data), logs (workload execution logs), unstructured (files/documents)';

-- add_user_api_keys.sql, user_api_keys_never_expire.sql, add_app_lake_keys.sql --

CREATE TABLE IF NOT EXISTS public.user_api_keys (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    name VARCHAR(100) NOT NULL,
    description TEXT,
    key_prefix VARCHAR(30) NOT NULL,  -- e.g., "pk_live_abc123def456"
    key_hash VARCHAR(255) NOT NULL,   -- bcrypt hash of the full key
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    last_used_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,            -- NULL = never expires
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- Name validation: 2-100 chars, alphanumeric + spaces/underscores/hyphens
    CONSTRAINT valid_key_name CHECK (
        char_length(name) >= 2 AND
        char_length(name) <= 100 AND
        name ~ '^[A-Za-z][A-Za-z0-9 _-]*$'
    ),
    -- Each user can only have one key with a given name
    CONSTRAINT unique_user_key_name UNIQUE (user_id, name)
);

-- Indexes for efficient lookups
CREATE INDEX IF NOT EXISTS idx_user_api_keys_user_id ON public.user_api_keys(user_id);
CREATE INDEX IF NOT EXISTS idx_user_api_keys_prefix ON public.user_api_keys(key_prefix);
CREATE INDEX IF NOT EXISTS idx_user_api_keys_active ON public.user_api_keys(user_id, is_active)
    WHERE is_active = TRUE;
CREATE INDEX IF NOT EXISTS idx_user_api_keys_expires ON public.user_api_keys(expires_at)
    WHERE is_active = TRUE;

-- Auto-update timestamp trigger
DROP TRIGGER IF EXISTS trigger_user_api_keys_updated_at ON public.user_api_keys;
CREATE TRIGGER trigger_user_api_keys_updated_at
    BEFORE UPDATE ON public.user_api_keys
    FOR EACH ROW
    EXECUTE FUNCTION public.update_updated_at_column();

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE public.user_api_keys IS 'Personal API keys for programmatic access. Keys are user-scoped, expire within 365 days (or never, expires_at NULL), and have restricted permissions.';
COMMENT ON COLUMN public.user_api_keys.key_prefix IS 'First 16+ chars of the key for identification (pk_live_xxx...). Used to look up the key for validation.';
COMMENT ON COLUMN public.user_api_keys.key_hash IS 'bcrypt hash of the full API key. The actual key is only shown once at creation time.';
COMMENT ON COLUMN public.user_api_keys.is_active IS 'If FALSE, the key has been revoked and cannot be used for authentication.';
COMMENT ON COLUMN public.user_api_keys.expires_at IS 'Expiration timestamp (1-365 days from creation). NULL = never expires.';

ALTER TABLE public.user_api_keys
    ADD COLUMN IF NOT EXISTS table_scope TEXT[],
    ADD COLUMN IF NOT EXISTS deploy_project TEXT;

-- add_runtime_versions.sql, version_deprecation.sql ----------------------------

ALTER TABLE compute.compute_builds
    ADD COLUMN IF NOT EXISTS version_number INTEGER,
    ADD COLUMN IF NOT EXISTS image_tag VARCHAR(255),
    ADD COLUMN IF NOT EXISTS dockerfile TEXT,
    ADD COLUMN IF NOT EXISTS note TEXT;
ALTER TABLE compute.compute_builds
    ADD COLUMN IF NOT EXISTS deprecated_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS deprecated_by UUID;
-- A lost race for a version number is an insert error, not two builds with one tag.
CREATE UNIQUE INDEX IF NOT EXISTS uq_compute_builds_runtime_version
    ON compute.compute_builds(runtime_id, version_number)
    WHERE version_number IS NOT NULL;
ALTER TABLE compute.compute_runtimes
    ADD COLUMN IF NOT EXISTS active_version_id UUID REFERENCES compute.compute_builds(id) ON DELETE SET NULL;
ALTER TABLE compute.compute_workspaces
    ADD COLUMN IF NOT EXISTS runtime_version_id UUID REFERENCES compute.compute_builds(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS idx_compute_builds_version
    ON compute.compute_builds(runtime_id, version_number DESC);
CREATE INDEX IF NOT EXISTS idx_compute_workspaces_runtime_version
    ON compute.compute_workspaces(runtime_version_id);

-- workload_pause.sql -----------------------------------------------------------

ALTER TYPE compute.workspace_status ADD VALUE IF NOT EXISTS 'paused';
ALTER TABLE compute.compute_workspaces
    ADD COLUMN IF NOT EXISTS paused_at TIMESTAMPTZ;
INSERT INTO public.feature_flags (flag_key, enabled, description)
VALUES ('workloads.pause_enabled', false,
        'Allow pausing a Development Workload (SIGSTOP; holds RAM, resumes instantly)')
ON CONFLICT (flag_key) DO NOTHING;

-- foundry_favorites.sql ---------------------------------------------------------

CREATE TABLE IF NOT EXISTS compute.foundry_favorites (
    user_id      UUID        NOT NULL,
    -- 'project' | 'workload'
    entity_type  TEXT        NOT NULL CHECK (entity_type IN ('project', 'workload')),
    -- project: '{workspace}/{project}' · workload: the runtime UUID as text
    entity_id    TEXT        NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, entity_type, entity_id)
);

-- The home page reads "everything this user starred, newest first".
CREATE INDEX IF NOT EXISTS idx_foundry_favorites_user
    ON compute.foundry_favorites (user_id, created_at DESC);

-- The deletion paths read "every row pointing at this entity", across users.
CREATE INDEX IF NOT EXISTS idx_foundry_favorites_entity
    ON compute.foundry_favorites (entity_type, entity_id);

-- model_runtime_type.sql: the container that runs Model Deployments --------------

INSERT INTO compute.compute_runtimes (slug, name, description, image, app_port, source_type, status, supported_types, supports_pause)
VALUES
    ('catalyst-mlserver', 'MLServer (Model Serving)',
        'Embedded inference engine for Model Deployments — pulls the pinned model version at startup and serves the V2 inference protocol (xgboost / sklearn / lightgbm / fenced pyfunc)',
        'git.atom.splittingatom.io/catalyst-containers/catalyst-mlserver:latest',
        8080, 'builtin', 'ready', ARRAY['model']::compute.runtime_type[], FALSE)
ON CONFLICT (slug) DO NOTHING;

-- add_query_history.sql -----------------------------------------------------------

CREATE TABLE IF NOT EXISTS public.query_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    sql TEXT NOT NULL,
    status VARCHAR(10) NOT NULL DEFAULT 'success',  -- 'success' | 'error'
    row_count INTEGER,
    duration_ms INTEGER,
    error_message TEXT,
    backend VARCHAR(20) DEFAULT 'duckdb',            -- 'duckdb' | 'datafusion'
    tables_referenced JSONB DEFAULT '[]'::jsonb,
    executed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Indexes for common query patterns
CREATE INDEX IF NOT EXISTS idx_qh_user_executed ON public.query_history(user_id, executed_at DESC);
CREATE INDEX IF NOT EXISTS idx_qh_status ON public.query_history(status);
CREATE INDEX IF NOT EXISTS idx_qh_duration ON public.query_history(duration_ms);
CREATE INDEX IF NOT EXISTS idx_qh_tables ON public.query_history USING GIN(tables_referenced);
CREATE INDEX IF NOT EXISTS idx_qh_sql_fts ON public.query_history USING GIN(to_tsvector('english', sql));

-- Auto-update trigger (reuses existing function from 01-catalyst-app-schema.sql)
DROP TRIGGER IF EXISTS update_query_history_updated_at ON public.query_history;
CREATE TRIGGER update_query_history_updated_at
    BEFORE UPDATE ON public.query_history
    FOR EACH ROW EXECUTE FUNCTION public.update_updated_at_column();

-- add_infra_audit_log.sql -----------------------------------------------------------

DO $$ BEGIN
    CREATE TYPE public.infra_action_type AS ENUM (
        'container_started',
        'container_stopped',
        'container_restarted',
        'stack_restarted'
    );
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

CREATE TABLE IF NOT EXISTS public.infra_audit_log (
    id BIGSERIAL PRIMARY KEY,
    action_type public.infra_action_type NOT NULL,
    user_id UUID REFERENCES public.users(id) ON DELETE SET NULL,
    container_id VARCHAR(128),
    container_name VARCHAR(255),
    stack_name VARCHAR(255),
    ip_address INET,
    user_agent TEXT,
    success BOOLEAN NOT NULL DEFAULT TRUE,
    error_message TEXT,
    details JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Indexes for efficient lookups
CREATE INDEX IF NOT EXISTS idx_infra_audit_log_user_id ON public.infra_audit_log(user_id);
CREATE INDEX IF NOT EXISTS idx_infra_audit_log_action_type ON public.infra_audit_log(action_type);
CREATE INDEX IF NOT EXISTS idx_infra_audit_log_created_at ON public.infra_audit_log(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_infra_audit_log_container_name ON public.infra_audit_log(container_name);
CREATE INDEX IF NOT EXISTS idx_infra_audit_log_stack_name ON public.infra_audit_log(stack_name);
