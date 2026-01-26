-- Enhanced Workload Logging Schema Migration
-- Adds user attribution, module context, and event logging for workloads

SET search_path TO public;

-- ============================================================================
-- ENUMS
-- ============================================================================

-- Workload log event types
DO $$ BEGIN
    CREATE TYPE workload_log_event_type AS ENUM (
        -- Lifecycle events
        'created',              -- Workload created
        'dispatched',           -- Sent to reactor
        'started',              -- Reactor began processing
        'progress',             -- Progress update received
        'completed',            -- Successfully finished
        'failed',               -- Execution failed
        'timeout',              -- Timed out
        'cancelled',            -- User cancelled

        -- Retry events
        'retry_scheduled',      -- Scheduled for retry
        'retry_started',        -- Retry attempt began

        -- Reactor events
        'reactor_assigned',     -- Assigned to specific reactor
        'reactor_reassigned',   -- Moved to different reactor
        'reactor_unavailable',  -- No reactor available

        -- Error events
        'validation_error',     -- Input validation failed
        'dispatch_error',       -- Failed to dispatch
        'callback_error'        -- Callback processing failed
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Log severity levels
DO $$ BEGIN
    CREATE TYPE log_severity AS ENUM (
        'debug',      -- Detailed diagnostic info
        'info',       -- Normal operational events
        'warning',    -- Potential issues
        'error',      -- Execution failures
        'critical'    -- System-level failures
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- ============================================================================
-- WORKLOADS TABLE CHANGES
-- ============================================================================

-- Add context columns to workloads table
ALTER TABLE workloads ADD COLUMN IF NOT EXISTS created_by UUID REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE workloads ADD COLUMN IF NOT EXISTS module VARCHAR(50);
ALTER TABLE workloads ADD COLUMN IF NOT EXISTS request_id UUID;

-- Create indexes for new columns
CREATE INDEX IF NOT EXISTS idx_workloads_created_by ON workloads(created_by);
CREATE INDEX IF NOT EXISTS idx_workloads_module ON workloads(module);

-- ============================================================================
-- WORKLOAD LOGS TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS workload_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Workload reference
    workload_id UUID NOT NULL,

    -- Context
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    service_account_id UUID REFERENCES service_accounts(id) ON DELETE SET NULL,
    module VARCHAR(50) NOT NULL,

    -- Event details
    event_type workload_log_event_type NOT NULL,
    severity log_severity NOT NULL DEFAULT 'info',
    message TEXT NOT NULL,
    details JSONB,

    -- Metadata
    ip_address INET,
    user_agent TEXT,
    request_id UUID,

    -- Timing
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Add foreign key constraint only if workloads table has entries
-- Use a deferred check to allow logs for workloads that may be deleted
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'workload_logs_workload_id_fkey'
    ) THEN
        -- We don't add FK constraint here to allow logs to persist after workload deletion
        -- Logs are historical records and should be retained
        NULL;
    END IF;
END $$;

-- ============================================================================
-- INDEXES
-- ============================================================================

-- Indexes for common query patterns
CREATE INDEX IF NOT EXISTS idx_workload_logs_workload_id ON workload_logs(workload_id);
CREATE INDEX IF NOT EXISTS idx_workload_logs_user_id ON workload_logs(user_id);
CREATE INDEX IF NOT EXISTS idx_workload_logs_module ON workload_logs(module);
CREATE INDEX IF NOT EXISTS idx_workload_logs_event_type ON workload_logs(event_type);
CREATE INDEX IF NOT EXISTS idx_workload_logs_severity ON workload_logs(severity);
CREATE INDEX IF NOT EXISTS idx_workload_logs_created_at ON workload_logs(created_at DESC);

-- Composite indexes for filtered queries
CREATE INDEX IF NOT EXISTS idx_workload_logs_user_module ON workload_logs(user_id, module);
CREATE INDEX IF NOT EXISTS idx_workload_logs_module_created ON workload_logs(module, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_workload_logs_workload_created ON workload_logs(workload_id, created_at DESC);

-- BRIN index for time-range queries on large datasets
CREATE INDEX IF NOT EXISTS idx_workload_logs_created_at_range ON workload_logs USING BRIN(created_at);

-- ============================================================================
-- DAILY STATS TABLE (for retention aggregation)
-- ============================================================================

CREATE TABLE IF NOT EXISTS workload_log_daily_stats (
    id SERIAL PRIMARY KEY,
    date DATE NOT NULL,
    module VARCHAR(50) NOT NULL,
    event_type workload_log_event_type NOT NULL,
    severity log_severity NOT NULL DEFAULT 'info',
    count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT unique_daily_stats UNIQUE (date, module, event_type, severity)
);

CREATE INDEX IF NOT EXISTS idx_workload_log_daily_stats_date ON workload_log_daily_stats(date DESC);
CREATE INDEX IF NOT EXISTS idx_workload_log_daily_stats_module ON workload_log_daily_stats(module);

-- ============================================================================
-- RETENTION POLICY FUNCTION
-- ============================================================================

CREATE OR REPLACE FUNCTION cleanup_old_workload_logs(retention_days INTEGER DEFAULT 90)
RETURNS TABLE(logs_deleted BIGINT, stats_created BIGINT) AS $$
DECLARE
    v_cutoff_date TIMESTAMPTZ;
    v_logs_deleted BIGINT;
    v_stats_created BIGINT;
BEGIN
    v_cutoff_date := NOW() - (retention_days || ' days')::INTERVAL;

    -- First, aggregate logs older than retention period into daily stats
    WITH aggregated AS (
        INSERT INTO workload_log_daily_stats (date, module, event_type, severity, count)
        SELECT
            DATE(created_at) as date,
            module,
            event_type,
            severity,
            COUNT(*)::INTEGER
        FROM workload_logs
        WHERE created_at < v_cutoff_date
        GROUP BY DATE(created_at), module, event_type, severity
        ON CONFLICT (date, module, event_type, severity)
        DO UPDATE SET count = workload_log_daily_stats.count + EXCLUDED.count
        RETURNING 1
    )
    SELECT COUNT(*) INTO v_stats_created FROM aggregated;

    -- Then delete the old logs
    WITH deleted AS (
        DELETE FROM workload_logs
        WHERE created_at < v_cutoff_date
        RETURNING 1
    )
    SELECT COUNT(*) INTO v_logs_deleted FROM deleted;

    RETURN QUERY SELECT v_logs_deleted, v_stats_created;
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- HELPER FUNCTIONS
-- ============================================================================

-- Function to get log counts by event type for a time range
CREATE OR REPLACE FUNCTION get_workload_log_event_counts(
    p_from_date TIMESTAMPTZ DEFAULT NULL,
    p_to_date TIMESTAMPTZ DEFAULT NULL,
    p_module VARCHAR DEFAULT NULL
)
RETURNS TABLE(event_type workload_log_event_type, count BIGINT) AS $$
BEGIN
    RETURN QUERY
    SELECT wl.event_type, COUNT(*)
    FROM workload_logs wl
    WHERE (p_from_date IS NULL OR wl.created_at >= p_from_date)
      AND (p_to_date IS NULL OR wl.created_at <= p_to_date)
      AND (p_module IS NULL OR wl.module = p_module)
    GROUP BY wl.event_type
    ORDER BY count DESC;
END;
$$ LANGUAGE plpgsql;

-- Function to get log counts by severity for a time range
CREATE OR REPLACE FUNCTION get_workload_log_severity_counts(
    p_from_date TIMESTAMPTZ DEFAULT NULL,
    p_to_date TIMESTAMPTZ DEFAULT NULL,
    p_module VARCHAR DEFAULT NULL
)
RETURNS TABLE(severity log_severity, count BIGINT) AS $$
BEGIN
    RETURN QUERY
    SELECT wl.severity, COUNT(*)
    FROM workload_logs wl
    WHERE (p_from_date IS NULL OR wl.created_at >= p_from_date)
      AND (p_to_date IS NULL OR wl.created_at <= p_to_date)
      AND (p_module IS NULL OR wl.module = p_module)
    GROUP BY wl.severity
    ORDER BY count DESC;
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE workload_logs IS 'Audit trail and event log for workload lifecycle events with user/module attribution';
COMMENT ON TABLE workload_log_daily_stats IS 'Aggregated daily statistics for workload logs (for long-term retention)';
COMMENT ON FUNCTION cleanup_old_workload_logs IS 'Aggregates and removes workload logs older than retention period';
COMMENT ON COLUMN workloads.created_by IS 'User who created this workload (NULL if service account or anonymous)';
COMMENT ON COLUMN workloads.module IS 'Module that initiated this workload (e.g., wrangling, query, scheduler)';
COMMENT ON COLUMN workloads.request_id IS 'Correlation ID for request tracing';
