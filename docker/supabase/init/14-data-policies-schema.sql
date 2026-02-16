-- Data Policies Schema (Catalyst Shield)
-- Lightweight fine-grained access control for Iceberg tables.
-- Phase 1: Table-level access control (allow/deny).
-- Phase 2: Column masking (redact/hash/nullify/partial).
-- Future: Row filtering, tag-based ABAC.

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

    -- Column masking (Phase 2)
    masking_columns TEXT[] NOT NULL DEFAULT '{}',
    masking_function VARCHAR(50),           -- redact, hash, nullify, partial
    masking_config JSONB NOT NULL DEFAULT '{}',

    -- Row filtering (Phase 3)
    filter_expression TEXT,                 -- SQL WHERE clause with variable substitution

    created_by UUID,
    updated_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- Masking policies must specify columns and function
    CONSTRAINT chk_masking_fields CHECK (
        policy_type != 'masking' OR (
            array_length(masking_columns, 1) > 0
            AND masking_function IS NOT NULL
            AND masking_function IN ('redact', 'hash', 'nullify', 'partial')
        )
    ),

    -- Row filter policies must specify a filter expression
    CONSTRAINT chk_row_filter_fields CHECK (
        policy_type != 'row_filter' OR (
            filter_expression IS NOT NULL
            AND char_length(filter_expression) > 0
        )
    )
);

-- ============================================================================
-- POLICY PRINCIPALS (who the policy applies to)
-- ============================================================================

CREATE TABLE IF NOT EXISTS policy_principals (
    id SERIAL PRIMARY KEY,
    policy_id UUID NOT NULL REFERENCES data_policies(id) ON DELETE CASCADE,
    group_id UUID,
    user_id UUID,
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
