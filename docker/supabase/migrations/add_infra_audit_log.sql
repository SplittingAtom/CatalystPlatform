-- ============================================================================
-- Infrastructure Audit Log Table Migration
-- ============================================================================
-- This migration adds the infra_audit_log table for tracking infrastructure
-- operations (container start/stop/restart, stack restart).
--
-- Run against the Supabase PostgreSQL database (port 5433)
-- ============================================================================

SET search_path TO public;

-- ============================================================================
-- ACTION TYPE ENUM
-- ============================================================================

DO $$ BEGIN
    CREATE TYPE infra_action_type AS ENUM (
        'container_started',
        'container_stopped',
        'container_restarted',
        'stack_restarted'
    );
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

-- ============================================================================
-- INFRASTRUCTURE AUDIT LOG TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS infra_audit_log (
    id BIGSERIAL PRIMARY KEY,
    action_type infra_action_type NOT NULL,
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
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
CREATE INDEX IF NOT EXISTS idx_infra_audit_log_user_id ON infra_audit_log(user_id);
CREATE INDEX IF NOT EXISTS idx_infra_audit_log_action_type ON infra_audit_log(action_type);
CREATE INDEX IF NOT EXISTS idx_infra_audit_log_created_at ON infra_audit_log(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_infra_audit_log_container_name ON infra_audit_log(container_name);
CREATE INDEX IF NOT EXISTS idx_infra_audit_log_stack_name ON infra_audit_log(stack_name);

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE infra_audit_log IS 'Audit log for infrastructure operations (container/stack control actions)';
COMMENT ON COLUMN infra_audit_log.action_type IS 'Type of infrastructure operation performed';
COMMENT ON COLUMN infra_audit_log.user_id IS 'User who performed the action (null if system-initiated)';
COMMENT ON COLUMN infra_audit_log.container_id IS 'Docker container ID (short ID) for container operations';
COMMENT ON COLUMN infra_audit_log.container_name IS 'Docker container name for container operations';
COMMENT ON COLUMN infra_audit_log.stack_name IS 'Docker Compose stack name for stack operations';
COMMENT ON COLUMN infra_audit_log.ip_address IS 'Client IP address';
COMMENT ON COLUMN infra_audit_log.user_agent IS 'Client user agent string';
COMMENT ON COLUMN infra_audit_log.success IS 'Whether the operation succeeded';
COMMENT ON COLUMN infra_audit_log.error_message IS 'Error message if operation failed';
COMMENT ON COLUMN infra_audit_log.details IS 'Additional operation details (JSON)';
