-- Configuration Management Schema for Catalyst Data Platform
-- Phase 2: Database-backed configuration with versioning and audit logging

-- ============================================================================
-- CONFIGURATION TABLE
-- Stores current configuration values with versioning
-- ============================================================================

CREATE TABLE IF NOT EXISTS app_config (
    id SERIAL PRIMARY KEY,
    config_key VARCHAR(255) NOT NULL,
    config_value JSONB NOT NULL,
    environment VARCHAR(50) NOT NULL DEFAULT 'production',
    version INTEGER NOT NULL DEFAULT 1,
    description TEXT,
    is_secret BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),

    -- Unique constraint on key + environment
    CONSTRAINT uq_config_key_env UNIQUE (config_key, environment)
);

-- Index for fast lookups
CREATE INDEX IF NOT EXISTS idx_app_config_key ON app_config(config_key);
CREATE INDEX IF NOT EXISTS idx_app_config_env ON app_config(environment);

-- ============================================================================
-- CONFIGURATION HISTORY TABLE
-- Tracks all historical versions of configuration values
-- ============================================================================

CREATE TABLE IF NOT EXISTS config_history (
    id SERIAL PRIMARY KEY,
    config_key VARCHAR(255) NOT NULL,
    config_value JSONB NOT NULL,
    version INTEGER NOT NULL,
    environment VARCHAR(50) NOT NULL,
    change_type VARCHAR(20) NOT NULL CHECK (change_type IN ('create', 'update', 'delete', 'rollback')),
    changed_by VARCHAR(255) DEFAULT 'system',
    changed_at TIMESTAMPTZ DEFAULT NOW(),
    change_reason TEXT,
    previous_value JSONB
);

-- Indexes for history queries
CREATE INDEX IF NOT EXISTS idx_config_history_key ON config_history(config_key);
CREATE INDEX IF NOT EXISTS idx_config_history_key_version ON config_history(config_key, version DESC);
CREATE INDEX IF NOT EXISTS idx_config_history_changed_at ON config_history(changed_at DESC);

-- ============================================================================
-- AUDIT LOG TABLE
-- General audit trail for all configuration-related actions
-- ============================================================================

CREATE TABLE IF NOT EXISTS audit_log (
    id SERIAL PRIMARY KEY,
    entity_type VARCHAR(50) NOT NULL,
    entity_key VARCHAR(255) NOT NULL,
    action VARCHAR(20) NOT NULL CHECK (action IN ('create', 'read', 'update', 'delete', 'rollback', 'toggle')),
    old_value JSONB,
    new_value JSONB,
    actor VARCHAR(255) DEFAULT 'system',
    actor_ip VARCHAR(45),
    performed_at TIMESTAMPTZ DEFAULT NOW(),
    metadata JSONB
);

-- Indexes for audit queries
CREATE INDEX IF NOT EXISTS idx_audit_log_entity ON audit_log(entity_type, entity_key);
CREATE INDEX IF NOT EXISTS idx_audit_log_performed_at ON audit_log(performed_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_log_actor ON audit_log(actor);

-- ============================================================================
-- FEATURE FLAGS TABLE
-- Simple feature toggles without complex targeting rules
-- ============================================================================

CREATE TABLE IF NOT EXISTS feature_flags (
    id SERIAL PRIMARY KEY,
    flag_key VARCHAR(255) NOT NULL UNIQUE,
    enabled BOOLEAN DEFAULT FALSE,
    description TEXT,
    metadata JSONB DEFAULT '{}',
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Index for flag lookups
CREATE INDEX IF NOT EXISTS idx_feature_flags_key ON feature_flags(flag_key);
CREATE INDEX IF NOT EXISTS idx_feature_flags_enabled ON feature_flags(enabled) WHERE enabled = TRUE;

-- ============================================================================
-- TRIGGER FUNCTION: Update timestamp on modification
-- ============================================================================

CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- Apply trigger to app_config
DROP TRIGGER IF EXISTS trigger_app_config_updated_at ON app_config;
CREATE TRIGGER trigger_app_config_updated_at
    BEFORE UPDATE ON app_config
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- Apply trigger to feature_flags
DROP TRIGGER IF EXISTS trigger_feature_flags_updated_at ON feature_flags;
CREATE TRIGGER trigger_feature_flags_updated_at
    BEFORE UPDATE ON feature_flags
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- HELPER FUNCTIONS
-- ============================================================================

-- Function to get resolved config (for future hierarchical config support)
CREATE OR REPLACE FUNCTION get_config(
    p_key VARCHAR(255),
    p_environment VARCHAR(50) DEFAULT 'production'
)
RETURNS JSONB AS $$
DECLARE
    result JSONB;
BEGIN
    SELECT config_value INTO result
    FROM app_config
    WHERE config_key = p_key AND environment = p_environment;

    RETURN result;
END;
$$ LANGUAGE plpgsql;

-- Function to check if a feature flag is enabled
CREATE OR REPLACE FUNCTION is_flag_enabled(p_flag_key VARCHAR(255))
RETURNS BOOLEAN AS $$
DECLARE
    result BOOLEAN;
BEGIN
    SELECT enabled INTO result
    FROM feature_flags
    WHERE flag_key = p_flag_key;

    RETURN COALESCE(result, FALSE);
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- SEED DATA (Optional default feature flags)
-- ============================================================================

-- Insert default feature flags if they don't exist
INSERT INTO feature_flags (flag_key, enabled, description)
VALUES
    ('dark_mode', TRUE, 'Enable dark mode UI theme'),
    ('experimental_features', FALSE, 'Enable experimental features'),
    ('maintenance_mode', FALSE, 'Put the application in maintenance mode'),
    ('api_rate_limiting', TRUE, 'Enable API rate limiting'),
    ('auth_enabled', FALSE, 'Enable authentication and RBAC. When disabled, all users have anonymous access with full permissions.')
ON CONFLICT (flag_key) DO NOTHING;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE app_config IS 'Stores application configuration with versioning support';
COMMENT ON TABLE config_history IS 'Audit trail of all configuration changes';
COMMENT ON TABLE audit_log IS 'General audit log for tracking all system changes';
COMMENT ON TABLE feature_flags IS 'Simple feature flag toggles';

COMMENT ON COLUMN app_config.config_key IS 'Dot-notation key like s3.endpoint or catalog.name';
COMMENT ON COLUMN app_config.config_value IS 'JSON value - can be string, number, boolean, or object';
COMMENT ON COLUMN app_config.is_secret IS 'If true, value should be masked in API responses';
COMMENT ON COLUMN config_history.change_type IS 'Type of change: create, update, delete, or rollback';
COMMENT ON COLUMN audit_log.entity_type IS 'Type of entity: config, feature_flag, etc.';
