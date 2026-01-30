-- Iceberg Table Maintenance Schema
-- Stores table maintenance history and health metrics
-- Run against the Supabase PostgreSQL database (port 5433)

SET search_path TO public;

-- ============================================================================
-- ENUMS
-- ============================================================================

-- Maintenance operation type enum
DO $$ BEGIN
    CREATE TYPE maintenance_operation_type AS ENUM (
        'snapshot_expiration',
        'health_analysis',
        'compaction',           -- Future: when PyIceberg supports
        'orphan_cleanup',       -- Future: when PyIceberg supports
        'manifest_rewrite',     -- Future: when PyIceberg supports
        'full_maintenance'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Maintenance status enum (reuse repair_status if compatible, or create new)
DO $$ BEGIN
    CREATE TYPE maintenance_status AS ENUM (
        'pending',
        'running',
        'completed',
        'failed',
        'skipped'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Maintenance trigger type enum
DO $$ BEGIN
    CREATE TYPE maintenance_trigger_type AS ENUM (
        'api',
        'scheduled',
        'manual',
        'auto'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- ============================================================================
-- ICEBERG MAINTENANCE HISTORY TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS iceberg_maintenance_history (
    id BIGSERIAL PRIMARY KEY,
    table_identifier VARCHAR(255) NOT NULL,
    namespace VARCHAR(255) NOT NULL,
    table_name VARCHAR(128) NOT NULL,
    operation_type maintenance_operation_type NOT NULL,
    status maintenance_status NOT NULL DEFAULT 'pending',
    metrics_before JSONB,
    metrics_after JSONB,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ,
    duration_ms INTEGER,
    error_message TEXT,
    snapshots_expired INTEGER DEFAULT 0,
    files_rewritten INTEGER DEFAULT 0,
    files_deleted INTEGER DEFAULT 0,
    bytes_reclaimed BIGINT DEFAULT 0,
    triggered_by maintenance_trigger_type NOT NULL DEFAULT 'api',
    triggered_by_user_id UUID,
    dry_run BOOLEAN NOT NULL DEFAULT FALSE
);

-- ============================================================================
-- INDEXES
-- ============================================================================

-- Primary query patterns
CREATE INDEX IF NOT EXISTS idx_maint_table_identifier
    ON iceberg_maintenance_history(table_identifier);
CREATE INDEX IF NOT EXISTS idx_maint_namespace
    ON iceberg_maintenance_history(namespace);
CREATE INDEX IF NOT EXISTS idx_maint_status
    ON iceberg_maintenance_history(status);
CREATE INDEX IF NOT EXISTS idx_maint_started_at
    ON iceberg_maintenance_history(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_maint_operation_type
    ON iceberg_maintenance_history(operation_type);
CREATE INDEX IF NOT EXISTS idx_maint_dry_run
    ON iceberg_maintenance_history(dry_run);

-- Composite index for common queries
CREATE INDEX IF NOT EXISTS idx_maint_table_status
    ON iceberg_maintenance_history(table_identifier, status);

-- ============================================================================
-- FEATURE FLAG
-- ============================================================================

INSERT INTO feature_flags (flag_key, enabled, description)
VALUES ('table_maintenance_enabled', true, 'Enable Iceberg table maintenance operations')
ON CONFLICT (flag_key) DO NOTHING;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE iceberg_maintenance_history IS 'Audit trail of all Iceberg table maintenance operations';
COMMENT ON COLUMN iceberg_maintenance_history.table_identifier IS 'Full table path (e.g., baseball.bronze.batting)';
COMMENT ON COLUMN iceberg_maintenance_history.namespace IS 'Iceberg namespace (e.g., baseball.bronze)';
COMMENT ON COLUMN iceberg_maintenance_history.table_name IS 'Table name within namespace';
COMMENT ON COLUMN iceberg_maintenance_history.operation_type IS 'Type of maintenance operation performed';
COMMENT ON COLUMN iceberg_maintenance_history.status IS 'Current status of the operation';
COMMENT ON COLUMN iceberg_maintenance_history.metrics_before IS 'Table metrics captured before operation';
COMMENT ON COLUMN iceberg_maintenance_history.metrics_after IS 'Table metrics captured after operation';
COMMENT ON COLUMN iceberg_maintenance_history.snapshots_expired IS 'Number of snapshots expired in this operation';
COMMENT ON COLUMN iceberg_maintenance_history.files_rewritten IS 'Number of data files rewritten (for compaction)';
COMMENT ON COLUMN iceberg_maintenance_history.files_deleted IS 'Number of orphan files deleted';
COMMENT ON COLUMN iceberg_maintenance_history.bytes_reclaimed IS 'Bytes of storage reclaimed';
COMMENT ON COLUMN iceberg_maintenance_history.triggered_by IS 'How the operation was triggered';
COMMENT ON COLUMN iceberg_maintenance_history.triggered_by_user_id IS 'User who triggered the operation (if applicable)';
COMMENT ON COLUMN iceberg_maintenance_history.dry_run IS 'If true, operation was simulated but not executed';
