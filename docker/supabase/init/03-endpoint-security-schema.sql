-- Endpoint Security Schema
-- Manages per-module API authentication policies

-- Use public schema for Catalyst app tables (auth schema is reserved for GoTrue)
SET search_path TO public;

-- ============================================================================
-- AUTH MODE ENUM
-- ============================================================================

DO $$ BEGIN
    CREATE TYPE auth_mode AS ENUM ('no_auth', 'key_auth');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- ============================================================================
-- API ENDPOINT POLICIES TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS api_endpoint_policies (
    id SERIAL PRIMARY KEY,
    module VARCHAR(50) NOT NULL UNIQUE,
    auth_mode auth_mode NOT NULL DEFAULT 'key_auth',
    description TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    updated_by VARCHAR(255) DEFAULT 'system',
    CONSTRAINT valid_module CHECK (module IN (
        'catalog', 'ingestion', 'wrangling', 'query', 'bi',
        'logs', 'scheduler', 'configurations', 'user_management',
        'functions', 'gists'
    ))
);

CREATE INDEX IF NOT EXISTS idx_api_endpoint_policies_module ON api_endpoint_policies(module);

-- Trigger for updated_at
DROP TRIGGER IF EXISTS trigger_api_endpoint_policies_updated_at ON api_endpoint_policies;
CREATE TRIGGER trigger_api_endpoint_policies_updated_at
    BEFORE UPDATE ON api_endpoint_policies
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- AUDIT TABLE FOR POLICY CHANGES
-- ============================================================================

CREATE TABLE IF NOT EXISTS api_endpoint_policy_audit (
    id BIGSERIAL PRIMARY KEY,
    module VARCHAR(50) NOT NULL,
    old_auth_mode auth_mode,
    new_auth_mode auth_mode NOT NULL,
    changed_by VARCHAR(255) NOT NULL,
    changed_at TIMESTAMPTZ DEFAULT NOW(),
    ip_address VARCHAR(45),
    reason TEXT
);

CREATE INDEX IF NOT EXISTS idx_api_endpoint_policy_audit_module ON api_endpoint_policy_audit(module);
CREATE INDEX IF NOT EXISTS idx_api_endpoint_policy_audit_changed_at ON api_endpoint_policy_audit(changed_at DESC);

-- ============================================================================
-- SEED DATA - Default all modules to key_auth
-- ============================================================================

INSERT INTO api_endpoint_policies (module, auth_mode, description) VALUES
    ('catalog', 'key_auth', 'Catalog browsing and table metadata'),
    ('ingestion', 'key_auth', 'Data ingestion from files and APIs'),
    ('wrangling', 'key_auth', 'Data transformation and wrangling sessions'),
    ('query', 'key_auth', 'SQL query execution'),
    ('bi', 'key_auth', 'Business intelligence dashboards and charts'),
    ('logs', 'key_auth', 'Application logs viewing'),
    ('scheduler', 'key_auth', 'Job scheduling and execution'),
    ('configurations', 'key_auth', 'System configuration management (protected)'),
    ('user_management', 'key_auth', 'User and role management (protected)'),
    ('functions', 'key_auth', 'Python function execution'),
    ('gists', 'key_auth', 'Code snippet storage and sharing')
ON CONFLICT (module) DO NOTHING;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE api_endpoint_policies IS 'Per-module API authentication policy configuration';
COMMENT ON TABLE api_endpoint_policy_audit IS 'Audit trail for endpoint security policy changes';
COMMENT ON COLUMN api_endpoint_policies.auth_mode IS 'no_auth = public access, key_auth = requires API key or JWT';
COMMENT ON COLUMN api_endpoint_policies.module IS 'Module name matching the platform modules';
