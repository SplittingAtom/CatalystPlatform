-- Authentication and RBAC Schema for Catalyst Data Platform
-- Stores application-level users, roles, groups, and permissions
-- Links to Supabase auth.users via supabase_id

-- ============================================================================
-- ENUMS
-- ============================================================================

-- Module types that can be protected
CREATE TYPE module_type AS ENUM (
    'catalog',
    'ingestion',
    'wrangling',
    'query',
    'bi',
    'notebook',
    'logs',
    'scheduler',
    'configurations',
    'user_management'
);

-- Access levels for permissions
CREATE TYPE access_level AS ENUM (
    'none',      -- No access
    'reader',    -- Read-only access
    'contributor' -- Full read/write access
);

-- Audit event types for auth actions
CREATE TYPE audit_event_type AS ENUM (
    'login_success',
    'login_failure',
    'logout',
    'token_refresh',
    'permission_denied',
    'password_change',
    'user_created',
    'user_updated',
    'user_deleted',
    'role_created',
    'role_updated',
    'role_deleted',
    'group_created',
    'group_updated',
    'group_deleted',
    'api_key_created',
    'api_key_rotated',
    'api_key_revoked',
    'permission_changed'
);

-- ============================================================================
-- ROLES TABLE
-- Personas like Data Engineer, Business Analyst, Data Scientist
-- ============================================================================

CREATE TABLE IF NOT EXISTS roles (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL UNIQUE,
    description TEXT,
    is_default BOOLEAN DEFAULT FALSE,  -- Default role for new users
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT valid_role_name CHECK (char_length(name) >= 2 AND char_length(name) <= 100)
);

-- Trigger for updated_at
DROP TRIGGER IF EXISTS trigger_roles_updated_at ON roles;
CREATE TRIGGER trigger_roles_updated_at
    BEFORE UPDATE ON roles
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- ROLE PERMISSIONS TABLE
-- Maps roles to module access levels
-- ============================================================================

CREATE TABLE IF NOT EXISTS role_permissions (
    id SERIAL PRIMARY KEY,
    role_id UUID NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    module module_type NOT NULL,
    access access_level NOT NULL DEFAULT 'none',
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT unique_role_module UNIQUE (role_id, module)
);

-- Trigger for updated_at
DROP TRIGGER IF EXISTS trigger_role_permissions_updated_at ON role_permissions;
CREATE TRIGGER trigger_role_permissions_updated_at
    BEFORE UPDATE ON role_permissions
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- Index for role lookups
CREATE INDEX IF NOT EXISTS idx_role_permissions_role_id ON role_permissions(role_id);

-- ============================================================================
-- USERS TABLE
-- Application users linked to Supabase auth.users
-- ============================================================================

CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    supabase_id UUID UNIQUE,              -- Link to Supabase auth.users.id
    email VARCHAR(255) NOT NULL UNIQUE,
    display_name VARCHAR(255),
    role_id UUID REFERENCES roles(id) ON DELETE SET NULL,
    is_active BOOLEAN DEFAULT TRUE,
    is_super_admin BOOLEAN DEFAULT FALSE, -- Bypasses all permission checks
    last_login_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT valid_email CHECK (email ~* '^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$')
);

-- Trigger for updated_at
DROP TRIGGER IF EXISTS trigger_users_updated_at ON users;
CREATE TRIGGER trigger_users_updated_at
    BEFORE UPDATE ON users
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- Indexes for users
CREATE INDEX IF NOT EXISTS idx_users_supabase_id ON users(supabase_id);
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE INDEX IF NOT EXISTS idx_users_role_id ON users(role_id);
CREATE INDEX IF NOT EXISTS idx_users_is_active ON users(is_active) WHERE is_active = TRUE;

-- ============================================================================
-- GROUPS TABLE
-- Team groupings with explicit permissions
-- ============================================================================

CREATE TABLE IF NOT EXISTS groups (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL UNIQUE,
    description TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT valid_group_name CHECK (char_length(name) >= 2 AND char_length(name) <= 100)
);

-- Trigger for updated_at
DROP TRIGGER IF EXISTS trigger_groups_updated_at ON groups;
CREATE TRIGGER trigger_groups_updated_at
    BEFORE UPDATE ON groups
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- GROUP PERMISSIONS TABLE
-- Maps groups to module access levels
-- ============================================================================

CREATE TABLE IF NOT EXISTS group_permissions (
    id SERIAL PRIMARY KEY,
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    module module_type NOT NULL,
    access access_level NOT NULL DEFAULT 'none',
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT unique_group_module UNIQUE (group_id, module)
);

-- Trigger for updated_at
DROP TRIGGER IF EXISTS trigger_group_permissions_updated_at ON group_permissions;
CREATE TRIGGER trigger_group_permissions_updated_at
    BEFORE UPDATE ON group_permissions
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- Index for group lookups
CREATE INDEX IF NOT EXISTS idx_group_permissions_group_id ON group_permissions(group_id);

-- ============================================================================
-- USER GROUPS TABLE
-- Many-to-many relationship between users and groups
-- ============================================================================

CREATE TABLE IF NOT EXISTS user_groups (
    id SERIAL PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT unique_user_group UNIQUE (user_id, group_id)
);

-- Indexes for membership lookups
CREATE INDEX IF NOT EXISTS idx_user_groups_user_id ON user_groups(user_id);
CREATE INDEX IF NOT EXISTS idx_user_groups_group_id ON user_groups(group_id);

-- ============================================================================
-- SERVICE ACCOUNTS TABLE
-- API key-based authentication for programmatic access
-- ============================================================================

CREATE TABLE IF NOT EXISTS service_accounts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL UNIQUE,
    description TEXT,
    key_prefix VARCHAR(20) NOT NULL,       -- e.g., "sk_live_abc123"
    key_hash VARCHAR(255) NOT NULL,        -- bcrypt hash of the full key
    role_id UUID REFERENCES roles(id) ON DELETE SET NULL,
    is_active BOOLEAN DEFAULT TRUE,
    last_used_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,                -- Optional expiration
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT valid_service_account_name CHECK (char_length(name) >= 2 AND char_length(name) <= 100)
);

-- Trigger for updated_at
DROP TRIGGER IF EXISTS trigger_service_accounts_updated_at ON service_accounts;
CREATE TRIGGER trigger_service_accounts_updated_at
    BEFORE UPDATE ON service_accounts
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- Indexes for service accounts
CREATE INDEX IF NOT EXISTS idx_service_accounts_key_prefix ON service_accounts(key_prefix);
CREATE INDEX IF NOT EXISTS idx_service_accounts_is_active ON service_accounts(is_active) WHERE is_active = TRUE;

-- ============================================================================
-- SERVICE ACCOUNT PERMISSIONS TABLE
-- Direct permissions for service accounts (overrides role)
-- ============================================================================

CREATE TABLE IF NOT EXISTS service_account_permissions (
    id SERIAL PRIMARY KEY,
    service_account_id UUID NOT NULL REFERENCES service_accounts(id) ON DELETE CASCADE,
    module module_type NOT NULL,
    access access_level NOT NULL DEFAULT 'none',
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT unique_service_account_module UNIQUE (service_account_id, module)
);

-- Trigger for updated_at
DROP TRIGGER IF EXISTS trigger_service_account_permissions_updated_at ON service_account_permissions;
CREATE TRIGGER trigger_service_account_permissions_updated_at
    BEFORE UPDATE ON service_account_permissions
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- Index for service account lookups
CREATE INDEX IF NOT EXISTS idx_service_account_permissions_account_id ON service_account_permissions(service_account_id);

-- ============================================================================
-- AUTH AUDIT LOG TABLE
-- Security audit trail for authentication events
-- ============================================================================

CREATE TABLE IF NOT EXISTS auth_audit_log (
    id BIGSERIAL PRIMARY KEY,
    event_type audit_event_type NOT NULL,
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    service_account_id UUID REFERENCES service_accounts(id) ON DELETE SET NULL,
    ip_address INET,
    user_agent TEXT,
    details JSONB,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Indexes for audit log queries
CREATE INDEX IF NOT EXISTS idx_auth_audit_log_event_type ON auth_audit_log(event_type);
CREATE INDEX IF NOT EXISTS idx_auth_audit_log_user_id ON auth_audit_log(user_id);
CREATE INDEX IF NOT EXISTS idx_auth_audit_log_created_at ON auth_audit_log(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_auth_audit_log_created_at_range ON auth_audit_log USING BRIN(created_at);

-- ============================================================================
-- HELPER FUNCTIONS
-- ============================================================================

-- Function to get effective permission for a user on a module
CREATE OR REPLACE FUNCTION get_effective_permission(p_user_id UUID, p_module module_type)
RETURNS access_level AS $$
DECLARE
    v_is_super_admin BOOLEAN;
    v_role_access access_level;
    v_max_group_access access_level;
    v_effective access_level;
BEGIN
    -- Check if super admin (bypass all checks)
    SELECT is_super_admin INTO v_is_super_admin
    FROM users WHERE id = p_user_id;

    IF v_is_super_admin THEN
        RETURN 'contributor'::access_level;
    END IF;

    -- Get role permission
    SELECT rp.access INTO v_role_access
    FROM users u
    JOIN role_permissions rp ON rp.role_id = u.role_id
    WHERE u.id = p_user_id AND rp.module = p_module;

    -- Get highest group permission
    SELECT MAX(gp.access) INTO v_max_group_access
    FROM user_groups ug
    JOIN group_permissions gp ON gp.group_id = ug.group_id
    WHERE ug.user_id = p_user_id AND gp.module = p_module;

    -- Return highest of role and group permissions
    v_effective := GREATEST(
        COALESCE(v_role_access, 'none'::access_level),
        COALESCE(v_max_group_access, 'none'::access_level)
    );

    RETURN v_effective;
END;
$$ LANGUAGE plpgsql;

-- Function to check if user has at least a specific access level
CREATE OR REPLACE FUNCTION has_access(p_user_id UUID, p_module module_type, p_required_access access_level)
RETURNS BOOLEAN AS $$
DECLARE
    v_effective access_level;
BEGIN
    v_effective := get_effective_permission(p_user_id, p_module);

    -- Compare access levels (contributor > reader > none)
    CASE p_required_access
        WHEN 'none' THEN RETURN TRUE;
        WHEN 'reader' THEN RETURN v_effective IN ('reader', 'contributor');
        WHEN 'contributor' THEN RETURN v_effective = 'contributor';
        ELSE RETURN FALSE;
    END CASE;
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- SEED DATA: Default Roles
-- ============================================================================

-- Insert default roles
INSERT INTO roles (id, name, description, is_default) VALUES
    ('r0000001-0000-0000-0000-000000000001'::UUID, 'Data Engineer', 'Full access to all data platform features', FALSE),
    ('r0000001-0000-0000-0000-000000000002'::UUID, 'Business Analyst', 'Read access to catalog and query, full access to BI', FALSE),
    ('r0000001-0000-0000-0000-000000000003'::UUID, 'Data Scientist', 'Read/write access to wrangling and notebook, read access to catalog', FALSE),
    ('r0000001-0000-0000-0000-000000000004'::UUID, 'Viewer', 'Read-only access to catalog and query results', TRUE)
ON CONFLICT (id) DO NOTHING;

-- Data Engineer permissions (full access)
INSERT INTO role_permissions (role_id, module, access) VALUES
    ('r0000001-0000-0000-0000-000000000001'::UUID, 'catalog', 'contributor'),
    ('r0000001-0000-0000-0000-000000000001'::UUID, 'ingestion', 'contributor'),
    ('r0000001-0000-0000-0000-000000000001'::UUID, 'wrangling', 'contributor'),
    ('r0000001-0000-0000-0000-000000000001'::UUID, 'query', 'contributor'),
    ('r0000001-0000-0000-0000-000000000001'::UUID, 'bi', 'contributor'),
    ('r0000001-0000-0000-0000-000000000001'::UUID, 'notebook', 'contributor'),
    ('r0000001-0000-0000-0000-000000000001'::UUID, 'logs', 'reader'),
    ('r0000001-0000-0000-0000-000000000001'::UUID, 'scheduler', 'contributor'),
    ('r0000001-0000-0000-0000-000000000001'::UUID, 'configurations', 'contributor'),
    ('r0000001-0000-0000-0000-000000000001'::UUID, 'user_management', 'none')
ON CONFLICT DO NOTHING;

-- Business Analyst permissions
INSERT INTO role_permissions (role_id, module, access) VALUES
    ('r0000001-0000-0000-0000-000000000002'::UUID, 'catalog', 'reader'),
    ('r0000001-0000-0000-0000-000000000002'::UUID, 'ingestion', 'none'),
    ('r0000001-0000-0000-0000-000000000002'::UUID, 'wrangling', 'none'),
    ('r0000001-0000-0000-0000-000000000002'::UUID, 'query', 'reader'),
    ('r0000001-0000-0000-0000-000000000002'::UUID, 'bi', 'contributor'),
    ('r0000001-0000-0000-0000-000000000002'::UUID, 'notebook', 'none'),
    ('r0000001-0000-0000-0000-000000000002'::UUID, 'logs', 'none'),
    ('r0000001-0000-0000-0000-000000000002'::UUID, 'scheduler', 'none'),
    ('r0000001-0000-0000-0000-000000000002'::UUID, 'configurations', 'none'),
    ('r0000001-0000-0000-0000-000000000002'::UUID, 'user_management', 'none')
ON CONFLICT DO NOTHING;

-- Data Scientist permissions
INSERT INTO role_permissions (role_id, module, access) VALUES
    ('r0000001-0000-0000-0000-000000000003'::UUID, 'catalog', 'reader'),
    ('r0000001-0000-0000-0000-000000000003'::UUID, 'ingestion', 'contributor'),
    ('r0000001-0000-0000-0000-000000000003'::UUID, 'wrangling', 'contributor'),
    ('r0000001-0000-0000-0000-000000000003'::UUID, 'query', 'contributor'),
    ('r0000001-0000-0000-0000-000000000003'::UUID, 'bi', 'reader'),
    ('r0000001-0000-0000-0000-000000000003'::UUID, 'notebook', 'contributor'),
    ('r0000001-0000-0000-0000-000000000003'::UUID, 'logs', 'none'),
    ('r0000001-0000-0000-0000-000000000003'::UUID, 'scheduler', 'none'),
    ('r0000001-0000-0000-0000-000000000003'::UUID, 'configurations', 'none'),
    ('r0000001-0000-0000-0000-000000000003'::UUID, 'user_management', 'none')
ON CONFLICT DO NOTHING;

-- Viewer permissions (read-only)
INSERT INTO role_permissions (role_id, module, access) VALUES
    ('r0000001-0000-0000-0000-000000000004'::UUID, 'catalog', 'reader'),
    ('r0000001-0000-0000-0000-000000000004'::UUID, 'ingestion', 'none'),
    ('r0000001-0000-0000-0000-000000000004'::UUID, 'wrangling', 'none'),
    ('r0000001-0000-0000-0000-000000000004'::UUID, 'query', 'reader'),
    ('r0000001-0000-0000-0000-000000000004'::UUID, 'bi', 'reader'),
    ('r0000001-0000-0000-0000-000000000004'::UUID, 'notebook', 'none'),
    ('r0000001-0000-0000-0000-000000000004'::UUID, 'logs', 'none'),
    ('r0000001-0000-0000-0000-000000000004'::UUID, 'scheduler', 'none'),
    ('r0000001-0000-0000-0000-000000000004'::UUID, 'configurations', 'none'),
    ('r0000001-0000-0000-0000-000000000004'::UUID, 'user_management', 'none')
ON CONFLICT DO NOTHING;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE roles IS 'Application roles (personas) with associated permissions';
COMMENT ON TABLE role_permissions IS 'Module access permissions for each role';
COMMENT ON TABLE users IS 'Application users linked to Supabase auth';
COMMENT ON TABLE groups IS 'User groups for team-based permissions';
COMMENT ON TABLE group_permissions IS 'Module access permissions for each group';
COMMENT ON TABLE user_groups IS 'Many-to-many relationship between users and groups';
COMMENT ON TABLE service_accounts IS 'API key-based service accounts for programmatic access';
COMMENT ON TABLE service_account_permissions IS 'Module access permissions for service accounts';
COMMENT ON TABLE auth_audit_log IS 'Security audit trail for authentication events';

COMMENT ON TYPE module_type IS 'Protected modules in the application';
COMMENT ON TYPE access_level IS 'Access levels: none < reader < contributor';
COMMENT ON TYPE audit_event_type IS 'Types of authentication-related events';

COMMENT ON FUNCTION get_effective_permission IS 'Calculate effective permission for user on module (max of role + groups)';
COMMENT ON FUNCTION has_access IS 'Check if user has at least the required access level on a module';
