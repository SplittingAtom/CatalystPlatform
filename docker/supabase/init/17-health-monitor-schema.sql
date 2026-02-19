-- Health Monitor Schema
-- Self-healing health checks with 48-hour uptime sparkline history
-- Run against the Supabase PostgreSQL database (port 5433)

SET search_path TO public;

-- ============================================================================
-- ENUMS
-- ============================================================================

-- Monitor status enum
DO $$ BEGIN
    CREATE TYPE monitor_status AS ENUM (
        'passing',
        'failing',
        'unknown',
        'paused'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Monitor event result enum
DO $$ BEGIN
    CREATE TYPE monitor_event_result AS ENUM (
        'pass',
        'fail'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Heal action status enum
DO $$ BEGIN
    CREATE TYPE heal_action_status AS ENUM (
        'success',
        'failure',
        'skipped'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- ============================================================================
-- HEALTH MONITORS TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS health_monitors (
    id BIGSERIAL PRIMARY KEY,
    check_key VARCHAR(100) UNIQUE NOT NULL,
    display_name VARCHAR(255) NOT NULL,
    description TEXT,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    cron_expression VARCHAR(100) NOT NULL DEFAULT '*/5 * * * *',
    consecutive_failure_threshold INT NOT NULL DEFAULT 3,
    heal_cooldown_seconds INT NOT NULL DEFAULT 300,
    max_heals_per_hour INT NOT NULL DEFAULT 5,
    config_overrides JSONB NOT NULL DEFAULT '{}',
    current_status monitor_status NOT NULL DEFAULT 'unknown',
    last_run_at TIMESTAMPTZ,
    last_heal_at TIMESTAMPTZ,
    consecutive_failures INT NOT NULL DEFAULT 0,
    heal_count_this_hour INT NOT NULL DEFAULT 0,
    heal_hour_bucket TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================================
-- HEALTH MONITOR EVENTS TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS health_monitor_events (
    id BIGSERIAL PRIMARY KEY,
    monitor_id BIGINT NOT NULL REFERENCES health_monitors(id) ON DELETE CASCADE,
    result monitor_event_result NOT NULL,
    ran_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    duration_ms INT,
    message TEXT,
    details JSONB DEFAULT '{}',
    pass_count INT NOT NULL DEFAULT 1,
    fail_count INT NOT NULL DEFAULT 0
);

-- ============================================================================
-- HEALTH HEAL LOG TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS health_heal_log (
    id BIGSERIAL PRIMARY KEY,
    monitor_id BIGINT NOT NULL REFERENCES health_monitors(id) ON DELETE CASCADE,
    attempted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    action VARCHAR(100) NOT NULL,
    status heal_action_status NOT NULL,
    details JSONB DEFAULT '{}',
    error_message TEXT
);

-- ============================================================================
-- INDEXES
-- ============================================================================

-- Events indexes (sparkline query performance)
CREATE INDEX IF NOT EXISTS idx_health_monitor_events_sparkline
    ON health_monitor_events(monitor_id, ran_at DESC);

CREATE INDEX IF NOT EXISTS idx_health_monitor_events_ran_at
    ON health_monitor_events(ran_at DESC);

-- Heal log indexes
CREATE INDEX IF NOT EXISTS idx_health_heal_log_monitor
    ON health_heal_log(monitor_id, attempted_at DESC);

-- Monitors index
CREATE INDEX IF NOT EXISTS idx_health_monitors_enabled
    ON health_monitors(enabled);

-- ============================================================================
-- SEED DATA
-- ============================================================================

INSERT INTO health_monitors (check_key, display_name, description, cron_expression, config_overrides)
VALUES
    ('api_liveness', 'API Liveness', 'HTTP GET to /health/simple to verify the API server is responding.', '*/5 * * * *',
     '{"timeout_seconds": 5, "endpoint": "http://localhost:8000/health/simple"}'),
    ('s3_connectivity', 'S3 Storage Connectivity', 'HeadBucket check on each enabled S3 storage bucket.', '*/10 * * * *',
     '{"timeout_seconds": 10}')
ON CONFLICT (check_key) DO NOTHING;

-- ============================================================================
-- FEATURE FLAG
-- ============================================================================

INSERT INTO feature_flags (flag_key, enabled, description)
VALUES ('health_monitor_enabled', TRUE, 'Enable Health Monitor with self-healing')
ON CONFLICT (flag_key) DO NOTHING;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE health_monitors IS 'Health check configurations with runtime state for self-healing monitors';
COMMENT ON COLUMN health_monitors.check_key IS 'Unique key matching the Python BaseHealthCheck.check_key';
COMMENT ON COLUMN health_monitors.cron_expression IS '5-field cron expression for scheduling checks';
COMMENT ON COLUMN health_monitors.config_overrides IS 'Check-specific configuration (timeout, endpoint, etc.)';
COMMENT ON COLUMN health_monitors.heal_hour_bucket IS 'Hour bucket for rate-limiting heal attempts';

COMMENT ON TABLE health_monitor_events IS 'Individual check execution results for sparkline visualization';
COMMENT ON COLUMN health_monitor_events.pass_count IS 'Number of sub-checks that passed (for multi-resource checks like S3)';
COMMENT ON COLUMN health_monitor_events.fail_count IS 'Number of sub-checks that failed';

COMMENT ON TABLE health_heal_log IS 'Audit trail of self-healing attempts';
