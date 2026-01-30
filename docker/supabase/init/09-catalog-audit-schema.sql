-- Catalog Audit Log Schema
-- Stores audit trail for catalog operations (SOC2/GDPR/HIPAA compliance)
-- Run against the Supabase PostgreSQL database (port 5433)

SET search_path TO public;

-- ============================================================================
-- ENUMS
-- ============================================================================

-- Operation type enum for type safety
DO $$ BEGIN
    CREATE TYPE catalog_operation_type AS ENUM (
        'create_namespace', 'drop_namespace', 'update_namespace',
        'create_table', 'drop_table', 'update_table',
        'add_column', 'drop_column', 'rename_column', 'update_column',
        'delete_rows', 'overwrite_filtered', 'rollback_table',
        'create_domain', 'drop_domain'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Resource type enum
DO $$ BEGIN
    CREATE TYPE catalog_resource_type AS ENUM (
        'namespace', 'table', 'column', 'domain'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Audit status enum
DO $$ BEGIN
    CREATE TYPE catalog_audit_status AS ENUM ('success', 'error');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- ============================================================================
-- CATALOG AUDIT LOG TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS catalog_audit_log (
    id BIGSERIAL PRIMARY KEY,
    timestamp TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    user_id VARCHAR(255),
    user_email VARCHAR(255),
    operation catalog_operation_type NOT NULL,
    resource_type catalog_resource_type NOT NULL,
    resource_identifier TEXT NOT NULL,
    status catalog_audit_status NOT NULL DEFAULT 'success',
    error_message TEXT,
    metadata JSONB DEFAULT '{}',
    ip_address INET,
    user_agent TEXT,
    duration_ms INTEGER
);

-- ============================================================================
-- INDEXES
-- ============================================================================

-- Primary query patterns
CREATE INDEX IF NOT EXISTS idx_catalog_audit_timestamp
    ON catalog_audit_log(timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_catalog_audit_resource
    ON catalog_audit_log(resource_identifier);
CREATE INDEX IF NOT EXISTS idx_catalog_audit_user
    ON catalog_audit_log(user_id);
CREATE INDEX IF NOT EXISTS idx_catalog_audit_operation
    ON catalog_audit_log(operation);
CREATE INDEX IF NOT EXISTS idx_catalog_audit_status
    ON catalog_audit_log(status);
CREATE INDEX IF NOT EXISTS idx_catalog_audit_resource_type
    ON catalog_audit_log(resource_type);

-- Composite index for resource history queries
CREATE INDEX IF NOT EXISTS idx_catalog_audit_resource_time
    ON catalog_audit_log(resource_identifier, timestamp DESC);

-- BRIN index for efficient time-range queries on large tables
CREATE INDEX IF NOT EXISTS idx_catalog_audit_timestamp_brin
    ON catalog_audit_log USING BRIN(timestamp);

-- ============================================================================
-- FEATURE FLAG
-- ============================================================================

INSERT INTO feature_flags (flag_key, enabled, description)
VALUES ('catalog_audit_enabled', true, 'Enable catalog change auditing for compliance')
ON CONFLICT (flag_key) DO NOTHING;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE catalog_audit_log IS 'Audit trail for catalog operations (SOC2/GDPR/HIPAA compliance)';
COMMENT ON COLUMN catalog_audit_log.resource_identifier IS 'Full resource path (e.g., baseball.bronze.batting)';
COMMENT ON COLUMN catalog_audit_log.metadata IS 'Operation-specific details (field_count, tier, etc.)';
COMMENT ON COLUMN catalog_audit_log.duration_ms IS 'Operation execution time in milliseconds';
COMMENT ON COLUMN catalog_audit_log.ip_address IS 'Client IP address for security auditing';
COMMENT ON COLUMN catalog_audit_log.user_agent IS 'Client user agent string';
