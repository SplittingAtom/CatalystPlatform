-- Catalog Health Checks & Auto-Repair Schema
-- Stores health check history, issues, and repair audit trail
-- Run against the Supabase PostgreSQL database (port 5433)

SET search_path TO public;

-- ============================================================================
-- ENUMS
-- ============================================================================

-- Health check type enum
DO $$ BEGIN
    CREATE TYPE health_check_type AS ENUM (
        'database_connectivity',
        'bucket_connectivity',
        'namespace_consistency',
        'table_accessibility',
        'snapshot_integrity',
        'orphan_detection'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Health status enum
DO $$ BEGIN
    CREATE TYPE health_status AS ENUM (
        'healthy',
        'warning',
        'error',
        'unknown'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Issue severity enum
DO $$ BEGIN
    CREATE TYPE issue_severity AS ENUM (
        'info',
        'warning',
        'error',
        'critical'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Repair status enum
DO $$ BEGIN
    CREATE TYPE repair_status AS ENUM (
        'pending',
        'in_progress',
        'completed',
        'failed',
        'skipped'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Trigger type enum
DO $$ BEGIN
    CREATE TYPE health_trigger_type AS ENUM (
        'scheduled',
        'manual',
        'startup',
        'api'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- ============================================================================
-- CATALOG HEALTH RUNS TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS catalog_health_runs (
    id BIGSERIAL PRIMARY KEY,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ,
    status health_status NOT NULL DEFAULT 'unknown',
    triggered_by VARCHAR(255),
    trigger_type health_trigger_type NOT NULL DEFAULT 'manual',
    check_types health_check_type[] NOT NULL DEFAULT '{}',
    include_expensive_checks BOOLEAN NOT NULL DEFAULT FALSE,
    total_checks INTEGER DEFAULT 0,
    passed_checks INTEGER DEFAULT 0,
    warning_checks INTEGER DEFAULT 0,
    failed_checks INTEGER DEFAULT 0,
    duration_ms INTEGER,
    summary JSONB DEFAULT '{}',
    error_message TEXT
);

-- ============================================================================
-- CATALOG HEALTH RESULTS TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS catalog_health_results (
    id BIGSERIAL PRIMARY KEY,
    run_id BIGINT NOT NULL REFERENCES catalog_health_runs(id) ON DELETE CASCADE,
    check_type health_check_type NOT NULL,
    status health_status NOT NULL,
    resource_type VARCHAR(50),
    resource_identifier TEXT,
    message TEXT,
    details JSONB DEFAULT '{}',
    duration_ms INTEGER,
    checked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================================
-- CATALOG ISSUES TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS catalog_issues (
    id BIGSERIAL PRIMARY KEY,
    first_detected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_detected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    resolved_at TIMESTAMPTZ,
    check_type health_check_type NOT NULL,
    severity issue_severity NOT NULL,
    resource_type VARCHAR(50),
    resource_identifier TEXT,
    issue_key VARCHAR(255) NOT NULL,
    title TEXT NOT NULL,
    description TEXT,
    suggested_action TEXT,
    detection_count INTEGER NOT NULL DEFAULT 1,
    is_resolved BOOLEAN NOT NULL DEFAULT FALSE,
    resolved_by VARCHAR(255),
    resolution_notes TEXT,
    metadata JSONB DEFAULT '{}',
    CONSTRAINT uq_catalog_issue_key UNIQUE (issue_key)
);

-- ============================================================================
-- CATALOG REPAIR HISTORY TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS catalog_repair_history (
    id BIGSERIAL PRIMARY KEY,
    issue_id BIGINT REFERENCES catalog_issues(id) ON DELETE SET NULL,
    initiated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ,
    initiated_by VARCHAR(255),
    dry_run BOOLEAN NOT NULL DEFAULT TRUE,
    repair_action VARCHAR(100) NOT NULL,
    status repair_status NOT NULL DEFAULT 'pending',
    resource_type VARCHAR(50),
    resource_identifier TEXT,
    before_state JSONB,
    after_state JSONB,
    error_message TEXT,
    duration_ms INTEGER
);

-- ============================================================================
-- INDEXES
-- ============================================================================

-- Health runs indexes
CREATE INDEX IF NOT EXISTS idx_health_runs_started_at
    ON catalog_health_runs(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_health_runs_status
    ON catalog_health_runs(status);
CREATE INDEX IF NOT EXISTS idx_health_runs_trigger_type
    ON catalog_health_runs(trigger_type);

-- Health results indexes
CREATE INDEX IF NOT EXISTS idx_health_results_run_id
    ON catalog_health_results(run_id);
CREATE INDEX IF NOT EXISTS idx_health_results_check_type
    ON catalog_health_results(check_type);
CREATE INDEX IF NOT EXISTS idx_health_results_status
    ON catalog_health_results(status);
CREATE INDEX IF NOT EXISTS idx_health_results_resource
    ON catalog_health_results(resource_identifier);

-- Issues indexes
CREATE INDEX IF NOT EXISTS idx_catalog_issues_severity
    ON catalog_issues(severity);
CREATE INDEX IF NOT EXISTS idx_catalog_issues_check_type
    ON catalog_issues(check_type);
CREATE INDEX IF NOT EXISTS idx_catalog_issues_resolved
    ON catalog_issues(is_resolved);
CREATE INDEX IF NOT EXISTS idx_catalog_issues_first_detected
    ON catalog_issues(first_detected_at DESC);
CREATE INDEX IF NOT EXISTS idx_catalog_issues_last_detected
    ON catalog_issues(last_detected_at DESC);
CREATE INDEX IF NOT EXISTS idx_catalog_issues_resource
    ON catalog_issues(resource_identifier);

-- Repair history indexes
CREATE INDEX IF NOT EXISTS idx_repair_history_issue_id
    ON catalog_repair_history(issue_id);
CREATE INDEX IF NOT EXISTS idx_repair_history_initiated_at
    ON catalog_repair_history(initiated_at DESC);
CREATE INDEX IF NOT EXISTS idx_repair_history_status
    ON catalog_repair_history(status);
CREATE INDEX IF NOT EXISTS idx_repair_history_action
    ON catalog_repair_history(repair_action);

-- ============================================================================
-- FEATURE FLAG
-- ============================================================================

INSERT INTO feature_flags (flag_key, enabled, description)
VALUES ('catalog_health_enabled', true, 'Enable catalog health checks and auto-repair')
ON CONFLICT (flag_key) DO NOTHING;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE catalog_health_runs IS 'Health check execution history with summary statistics';
COMMENT ON COLUMN catalog_health_runs.check_types IS 'Array of check types that were run';
COMMENT ON COLUMN catalog_health_runs.include_expensive_checks IS 'Whether expensive checks like snapshot_integrity were included';
COMMENT ON COLUMN catalog_health_runs.summary IS 'JSON summary of results by check type';

COMMENT ON TABLE catalog_health_results IS 'Individual check results from each health run';
COMMENT ON COLUMN catalog_health_results.resource_type IS 'Type of resource checked (bucket, namespace, table, etc.)';
COMMENT ON COLUMN catalog_health_results.resource_identifier IS 'Full path to the resource (e.g., baseball.bronze.batting)';
COMMENT ON COLUMN catalog_health_results.details IS 'Additional check-specific details';

COMMENT ON TABLE catalog_issues IS 'Persistent issue tracking with deduplication by issue_key';
COMMENT ON COLUMN catalog_issues.issue_key IS 'Unique key for deduplication (e.g., check_type:resource:issue_type)';
COMMENT ON COLUMN catalog_issues.detection_count IS 'Number of times this issue has been detected';
COMMENT ON COLUMN catalog_issues.suggested_action IS 'Recommended repair action for this issue';

COMMENT ON TABLE catalog_repair_history IS 'Audit trail of all repair attempts (both dry-run and actual)';
COMMENT ON COLUMN catalog_repair_history.dry_run IS 'If true, repair was simulated but not executed';
COMMENT ON COLUMN catalog_repair_history.before_state IS 'State of the resource before repair';
COMMENT ON COLUMN catalog_repair_history.after_state IS 'State of the resource after repair';
