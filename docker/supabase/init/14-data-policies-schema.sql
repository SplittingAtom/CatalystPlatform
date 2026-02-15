-- Data Policies Schema (Catalyst Shield)
-- Lightweight fine-grained access control for Iceberg tables.
-- Phase 1: Table-level access control (allow/deny).
-- Future: Column masking, row filtering, tag-based ABAC.

-- Use public schema for Catalyst app tables (auth schema is reserved for GoTrue)
SET search_path TO public;

-- ============================================================================
-- ENUMS
-- ============================================================================

DO $$ BEGIN
    CREATE TYPE policy_effect AS ENUM ('allow', 'deny');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

DO $$ BEGIN
    CREATE TYPE policy_type AS ENUM ('access', 'masking', 'row_filter');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- ============================================================================
-- CORE POLICY TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS data_policies (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL UNIQUE,
    description TEXT,
    policy_type policy_type NOT NULL DEFAULT 'access',

    -- Resource targeting (supports wildcards: * and prefix*)
    catalog_pattern VARCHAR(255) NOT NULL DEFAULT '*',
    namespace_pattern VARCHAR(255) NOT NULL DEFAULT '*',
    table_pattern VARCHAR(255) NOT NULL DEFAULT '*',

    effect policy_effect NOT NULL DEFAULT 'deny',
    priority INTEGER NOT NULL DEFAULT 0,  -- higher = evaluated first
    is_enabled BOOLEAN NOT NULL DEFAULT true,

    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================================
-- POLICY PRINCIPALS (who the policy applies to)
-- ============================================================================

CREATE TABLE IF NOT EXISTS policy_principals (
    id SERIAL PRIMARY KEY,
    policy_id UUID NOT NULL REFERENCES data_policies(id) ON DELETE CASCADE,
    group_id UUID REFERENCES groups(id) ON DELETE CASCADE,
    user_id UUID REFERENCES users(id) ON DELETE CASCADE,
    CONSTRAINT chk_principal CHECK (
        (group_id IS NOT NULL AND user_id IS NULL) OR
        (group_id IS NULL AND user_id IS NOT NULL)
    ),
    CONSTRAINT uq_policy_principal UNIQUE (policy_id, group_id, user_id)
);

-- ============================================================================
-- AUDIT LOG
-- ============================================================================

CREATE TABLE IF NOT EXISTS policy_audit_log (
    id BIGSERIAL PRIMARY KEY,
    policy_id UUID,
    policy_name VARCHAR(255),
    user_id UUID NOT NULL,
    user_email VARCHAR(255),
    table_identifier VARCHAR(768),  -- catalog.namespace.table
    effect policy_effect NOT NULL,
    reason TEXT,
    ip_address INET,
    evaluated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================================
-- INDEXES
-- ============================================================================

CREATE INDEX IF NOT EXISTS idx_data_policies_enabled ON data_policies (is_enabled) WHERE is_enabled = true;
CREATE INDEX IF NOT EXISTS idx_data_policies_priority ON data_policies (priority DESC);
CREATE INDEX IF NOT EXISTS idx_data_policies_type ON data_policies (policy_type);
CREATE INDEX IF NOT EXISTS idx_policy_principals_policy ON policy_principals (policy_id);
CREATE INDEX IF NOT EXISTS idx_policy_principals_group ON policy_principals (group_id);
CREATE INDEX IF NOT EXISTS idx_policy_principals_user ON policy_principals (user_id);
CREATE INDEX IF NOT EXISTS idx_policy_audit_log_user ON policy_audit_log (user_id);
CREATE INDEX IF NOT EXISTS idx_policy_audit_log_time ON policy_audit_log (evaluated_at DESC);
CREATE INDEX IF NOT EXISTS idx_policy_audit_log_table ON policy_audit_log (table_identifier);
