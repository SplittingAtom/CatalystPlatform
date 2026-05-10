-- Catalyst Application Schema Migration to Supabase
-- This file creates config, auth, BI, and gists tables
-- Run against the Supabase PostgreSQL database (port 5433)

-- Use public schema for Catalyst app tables (auth schema is reserved for GoTrue)
SET search_path TO public;

-- ============================================================================
-- SHARED TRIGGER FUNCTION
-- ============================================================================

CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- CONFIGURATION SCHEMA (from 02-config-schema.sql)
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
    CONSTRAINT uq_config_key_env UNIQUE (config_key, environment)
);

CREATE INDEX IF NOT EXISTS idx_app_config_key ON app_config(config_key);
CREATE INDEX IF NOT EXISTS idx_app_config_env ON app_config(environment);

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

CREATE INDEX IF NOT EXISTS idx_config_history_key ON config_history(config_key);
CREATE INDEX IF NOT EXISTS idx_config_history_key_version ON config_history(config_key, version DESC);
CREATE INDEX IF NOT EXISTS idx_config_history_changed_at ON config_history(changed_at DESC);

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

CREATE INDEX IF NOT EXISTS idx_audit_log_entity ON audit_log(entity_type, entity_key);
CREATE INDEX IF NOT EXISTS idx_audit_log_performed_at ON audit_log(performed_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_log_actor ON audit_log(actor);

CREATE TABLE IF NOT EXISTS feature_flags (
    id SERIAL PRIMARY KEY,
    flag_key VARCHAR(255) NOT NULL UNIQUE,
    enabled BOOLEAN DEFAULT FALSE,
    description TEXT,
    metadata JSONB DEFAULT '{}',
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_feature_flags_key ON feature_flags(flag_key);
CREATE INDEX IF NOT EXISTS idx_feature_flags_enabled ON feature_flags(enabled) WHERE enabled = TRUE;

-- Triggers for config tables
DROP TRIGGER IF EXISTS trigger_app_config_updated_at ON app_config;
CREATE TRIGGER trigger_app_config_updated_at
    BEFORE UPDATE ON app_config
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

DROP TRIGGER IF EXISTS trigger_feature_flags_updated_at ON feature_flags;
CREATE TRIGGER trigger_feature_flags_updated_at
    BEFORE UPDATE ON feature_flags
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- Helper functions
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
-- AUTH SCHEMA (from 04-auth-schema.sql)
-- ============================================================================

-- ENUMS
DO $$ BEGIN
    CREATE TYPE module_type AS ENUM (
        'catalog', 'ingestion', 'wrangling', 'query', 'bi',
        'logs', 'scheduler', 'configurations', 'user_management'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

DO $$ BEGIN
    CREATE TYPE access_level AS ENUM ('none', 'reader', 'contributor');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

DO $$ BEGIN
    CREATE TYPE audit_event_type AS ENUM (
        'login_success', 'login_failure', 'logout', 'token_refresh',
        'permission_denied', 'password_change', 'user_created', 'user_updated',
        'user_deleted', 'role_created', 'role_updated', 'role_deleted',
        'group_created', 'group_updated', 'group_deleted', 'api_key_created',
        'api_key_rotated', 'api_key_revoked', 'permission_changed',
        -- Personal API key events
        'personal_key_created', 'personal_key_rotated', 'personal_key_revoked',
        'personal_key_expired', 'personal_keys_revoked_password_change'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Roles table
CREATE TABLE IF NOT EXISTS roles (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL UNIQUE,
    description TEXT,
    is_default BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT valid_role_name CHECK (char_length(name) >= 2 AND char_length(name) <= 100)
);

DROP TRIGGER IF EXISTS trigger_roles_updated_at ON roles;
CREATE TRIGGER trigger_roles_updated_at
    BEFORE UPDATE ON roles
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- Role permissions table
CREATE TABLE IF NOT EXISTS role_permissions (
    id SERIAL PRIMARY KEY,
    role_id UUID NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    module module_type NOT NULL,
    access access_level NOT NULL DEFAULT 'none',
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT unique_role_module UNIQUE (role_id, module)
);

DROP TRIGGER IF EXISTS trigger_role_permissions_updated_at ON role_permissions;
CREATE TRIGGER trigger_role_permissions_updated_at
    BEFORE UPDATE ON role_permissions
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

CREATE INDEX IF NOT EXISTS idx_role_permissions_role_id ON role_permissions(role_id);

-- Users table
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    supabase_id UUID UNIQUE,
    email VARCHAR(255) NOT NULL UNIQUE,
    display_name VARCHAR(255),
    role_id UUID REFERENCES roles(id) ON DELETE SET NULL,
    is_active BOOLEAN DEFAULT TRUE,
    is_super_admin BOOLEAN DEFAULT FALSE,
    last_login_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT valid_email CHECK (email ~* '^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$')
);

DROP TRIGGER IF EXISTS trigger_users_updated_at ON users;
CREATE TRIGGER trigger_users_updated_at
    BEFORE UPDATE ON users
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

CREATE INDEX IF NOT EXISTS idx_users_supabase_id ON users(supabase_id);
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE INDEX IF NOT EXISTS idx_users_role_id ON users(role_id);
CREATE INDEX IF NOT EXISTS idx_users_is_active ON users(is_active) WHERE is_active = TRUE;

-- Groups table
CREATE TABLE IF NOT EXISTS groups (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL UNIQUE,
    description TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT valid_group_name CHECK (char_length(name) >= 2 AND char_length(name) <= 100)
);

DROP TRIGGER IF EXISTS trigger_groups_updated_at ON groups;
CREATE TRIGGER trigger_groups_updated_at
    BEFORE UPDATE ON groups
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- Group permissions table
CREATE TABLE IF NOT EXISTS group_permissions (
    id SERIAL PRIMARY KEY,
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    module module_type NOT NULL,
    access access_level NOT NULL DEFAULT 'none',
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT unique_group_module UNIQUE (group_id, module)
);

DROP TRIGGER IF EXISTS trigger_group_permissions_updated_at ON group_permissions;
CREATE TRIGGER trigger_group_permissions_updated_at
    BEFORE UPDATE ON group_permissions
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

CREATE INDEX IF NOT EXISTS idx_group_permissions_group_id ON group_permissions(group_id);

-- User groups table
CREATE TABLE IF NOT EXISTS user_groups (
    id SERIAL PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT unique_user_group UNIQUE (user_id, group_id)
);

CREATE INDEX IF NOT EXISTS idx_user_groups_user_id ON user_groups(user_id);
CREATE INDEX IF NOT EXISTS idx_user_groups_group_id ON user_groups(group_id);

-- Service accounts table
CREATE TABLE IF NOT EXISTS service_accounts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL UNIQUE,
    description TEXT,
    key_prefix VARCHAR(20) NOT NULL,
    key_hash VARCHAR(255) NOT NULL,
    role_id UUID REFERENCES roles(id) ON DELETE SET NULL,
    is_active BOOLEAN DEFAULT TRUE,
    last_used_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT valid_service_account_name CHECK (char_length(name) >= 2 AND char_length(name) <= 100)
);

DROP TRIGGER IF EXISTS trigger_service_accounts_updated_at ON service_accounts;
CREATE TRIGGER trigger_service_accounts_updated_at
    BEFORE UPDATE ON service_accounts
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

CREATE INDEX IF NOT EXISTS idx_service_accounts_key_prefix ON service_accounts(key_prefix);
CREATE INDEX IF NOT EXISTS idx_service_accounts_is_active ON service_accounts(is_active) WHERE is_active = TRUE;

-- Service account permissions table
CREATE TABLE IF NOT EXISTS service_account_permissions (
    id SERIAL PRIMARY KEY,
    service_account_id UUID NOT NULL REFERENCES service_accounts(id) ON DELETE CASCADE,
    module module_type NOT NULL,
    access access_level NOT NULL DEFAULT 'none',
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT unique_service_account_module UNIQUE (service_account_id, module)
);

DROP TRIGGER IF EXISTS trigger_service_account_permissions_updated_at ON service_account_permissions;
CREATE TRIGGER trigger_service_account_permissions_updated_at
    BEFORE UPDATE ON service_account_permissions
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

CREATE INDEX IF NOT EXISTS idx_service_account_permissions_account_id ON service_account_permissions(service_account_id);

-- Auth audit log table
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

CREATE INDEX IF NOT EXISTS idx_auth_audit_log_event_type ON auth_audit_log(event_type);
CREATE INDEX IF NOT EXISTS idx_auth_audit_log_user_id ON auth_audit_log(user_id);
CREATE INDEX IF NOT EXISTS idx_auth_audit_log_created_at ON auth_audit_log(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_auth_audit_log_created_at_range ON auth_audit_log USING BRIN(created_at);

-- Auth helper functions
CREATE OR REPLACE FUNCTION get_effective_permission(p_user_id UUID, p_module module_type)
RETURNS access_level AS $$
DECLARE
    v_is_super_admin BOOLEAN;
    v_role_access access_level;
    v_max_group_access access_level;
    v_effective access_level;
BEGIN
    SELECT is_super_admin INTO v_is_super_admin
    FROM users WHERE id = p_user_id;

    IF v_is_super_admin THEN
        RETURN 'contributor'::access_level;
    END IF;

    SELECT rp.access INTO v_role_access
    FROM users u
    JOIN role_permissions rp ON rp.role_id = u.role_id
    WHERE u.id = p_user_id AND rp.module = p_module;

    SELECT MAX(gp.access) INTO v_max_group_access
    FROM user_groups ug
    JOIN group_permissions gp ON gp.group_id = ug.group_id
    WHERE ug.user_id = p_user_id AND gp.module = p_module;

    v_effective := GREATEST(
        COALESCE(v_role_access, 'none'::access_level),
        COALESCE(v_max_group_access, 'none'::access_level)
    );

    RETURN v_effective;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION has_access(p_user_id UUID, p_module module_type, p_required_access access_level)
RETURNS BOOLEAN AS $$
DECLARE
    v_effective access_level;
BEGIN
    v_effective := get_effective_permission(p_user_id, p_module);

    CASE p_required_access
        WHEN 'none' THEN RETURN TRUE;
        WHEN 'reader' THEN RETURN v_effective IN ('reader', 'contributor');
        WHEN 'contributor' THEN RETURN v_effective = 'contributor';
        ELSE RETURN FALSE;
    END CASE;
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- BI SCHEMA (from 03-bi-schema.sql)
-- ============================================================================

CREATE TABLE IF NOT EXISTS bi_dashboards (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    description TEXT,
    owner_id VARCHAR(255) NOT NULL DEFAULT 'anon',
    layout JSONB NOT NULL DEFAULT '[]',
    settings JSONB NOT NULL DEFAULT '{}',
    global_filters JSONB NOT NULL DEFAULT '[]',
    is_template BOOLEAN DEFAULT FALSE,
    is_public BOOLEAN DEFAULT FALSE,
    template_id UUID REFERENCES bi_dashboards(id),
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT valid_name CHECK (char_length(name) >= 1 AND char_length(name) <= 255)
);

CREATE INDEX IF NOT EXISTS idx_bi_dashboards_owner ON bi_dashboards(owner_id);
CREATE INDEX IF NOT EXISTS idx_bi_dashboards_template ON bi_dashboards(is_template) WHERE is_template = TRUE;
CREATE INDEX IF NOT EXISTS idx_bi_dashboards_public ON bi_dashboards(is_public) WHERE is_public = TRUE;
CREATE INDEX IF NOT EXISTS idx_bi_dashboards_updated ON bi_dashboards(updated_at DESC);

CREATE TABLE IF NOT EXISTS bi_dashboard_versions (
    id SERIAL PRIMARY KEY,
    dashboard_id UUID NOT NULL REFERENCES bi_dashboards(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    name VARCHAR(255) NOT NULL,
    description TEXT,
    layout JSONB NOT NULL,
    settings JSONB NOT NULL,
    global_filters JSONB NOT NULL,
    change_type VARCHAR(20) NOT NULL CHECK (change_type IN ('create', 'update', 'restore')),
    changed_by VARCHAR(255) DEFAULT 'system',
    changed_at TIMESTAMPTZ DEFAULT NOW(),
    change_reason TEXT,
    previous_layout JSONB,
    previous_settings JSONB
);

CREATE INDEX IF NOT EXISTS idx_bi_dashboard_versions_dashboard ON bi_dashboard_versions(dashboard_id);
CREATE INDEX IF NOT EXISTS idx_bi_dashboard_versions_version ON bi_dashboard_versions(dashboard_id, version DESC);

CREATE TABLE IF NOT EXISTS bi_charts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dashboard_id UUID NOT NULL REFERENCES bi_dashboards(id) ON DELETE CASCADE,
    name VARCHAR(255) NOT NULL,
    description TEXT,
    chart_type VARCHAR(50) NOT NULL,
    data_source JSONB NOT NULL,
    chart_config JSONB NOT NULL DEFAULT '{}',
    layout_config JSONB NOT NULL DEFAULT '{"x": 0, "y": 0, "w": 6, "h": 4}',
    filters JSONB NOT NULL DEFAULT '[]',
    drill_down JSONB,
    cache_ttl INTEGER DEFAULT 60,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT valid_chart_type CHECK (chart_type IN (
        'bar', 'line', 'area', 'pie', 'donut', 'scatter',
        'gauge', 'kpi', 'treemap', 'table',
        'heatmap', 'funnel', 'radar', 'waterfall', 'boxplot',
        'sankey', 'sunburst', 'candlestick', 'parallel', 'calendar'
    ))
);

CREATE INDEX IF NOT EXISTS idx_bi_charts_dashboard ON bi_charts(dashboard_id);
CREATE INDEX IF NOT EXISTS idx_bi_charts_type ON bi_charts(chart_type);

CREATE TABLE IF NOT EXISTS bi_templates (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    description TEXT,
    category VARCHAR(100) NOT NULL DEFAULT 'general',
    thumbnail_url TEXT,
    dashboard_config JSONB NOT NULL,
    tags TEXT[] DEFAULT '{}',
    is_active BOOLEAN DEFAULT TRUE,
    usage_count INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_bi_templates_category ON bi_templates(category);
CREATE INDEX IF NOT EXISTS idx_bi_templates_active ON bi_templates(is_active) WHERE is_active = TRUE;
CREATE INDEX IF NOT EXISTS idx_bi_templates_tags ON bi_templates USING GIN(tags);

-- BI triggers
DROP TRIGGER IF EXISTS trigger_bi_dashboards_updated_at ON bi_dashboards;
CREATE TRIGGER trigger_bi_dashboards_updated_at
    BEFORE UPDATE ON bi_dashboards
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

DROP TRIGGER IF EXISTS trigger_bi_charts_updated_at ON bi_charts;
CREATE TRIGGER trigger_bi_charts_updated_at
    BEFORE UPDATE ON bi_charts
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

DROP TRIGGER IF EXISTS trigger_bi_templates_updated_at ON bi_templates;
CREATE TRIGGER trigger_bi_templates_updated_at
    BEFORE UPDATE ON bi_templates
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- BI helper functions
CREATE OR REPLACE FUNCTION increment_dashboard_version()
RETURNS TRIGGER AS $$
BEGIN
    NEW.version = OLD.version + 1;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trigger_bi_dashboards_version ON bi_dashboards;
CREATE TRIGGER trigger_bi_dashboards_version
    BEFORE UPDATE ON bi_dashboards
    FOR EACH ROW
    WHEN (OLD.layout IS DISTINCT FROM NEW.layout OR
          OLD.settings IS DISTINCT FROM NEW.settings OR
          OLD.global_filters IS DISTINCT FROM NEW.global_filters)
    EXECUTE FUNCTION increment_dashboard_version();

CREATE OR REPLACE FUNCTION increment_chart_version()
RETURNS TRIGGER AS $$
BEGIN
    NEW.version = OLD.version + 1;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trigger_bi_charts_version ON bi_charts;
CREATE TRIGGER trigger_bi_charts_version
    BEFORE UPDATE ON bi_charts
    FOR EACH ROW
    WHEN (OLD.data_source IS DISTINCT FROM NEW.data_source OR
          OLD.chart_config IS DISTINCT FROM NEW.chart_config OR
          OLD.filters IS DISTINCT FROM NEW.filters)
    EXECUTE FUNCTION increment_chart_version();

CREATE OR REPLACE FUNCTION increment_template_usage(p_template_id UUID)
RETURNS VOID AS $$
BEGIN
    UPDATE bi_templates
    SET usage_count = usage_count + 1
    WHERE id = p_template_id;
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- GISTS SCHEMA (from 05-gists-schema.sql)
-- ============================================================================

DO $$ BEGIN
    CREATE TYPE gist_visibility AS ENUM ('private', 'group', 'public');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

DO $$ BEGIN
    CREATE TYPE gist_language AS ENUM (
        'sql', 'python', 'json', 'yaml', 'javascript', 'typescript',
        'markdown', 'text', 'bash', 'toml', 'xml', 'csv'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

DO $$ BEGIN
    CREATE TYPE gist_change_type AS ENUM ('create', 'update', 'restore');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

CREATE TABLE IF NOT EXISTS gists (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title VARCHAR(255) NOT NULL,
    description TEXT,
    language gist_language NOT NULL DEFAULT 'sql',
    content TEXT NOT NULL DEFAULT '',
    owner_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    visibility gist_visibility NOT NULL DEFAULT 'private',
    fork_of UUID REFERENCES gists(id) ON DELETE SET NULL,
    version INTEGER NOT NULL DEFAULT 1,
    view_count INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT valid_gist_title CHECK (char_length(title) >= 1 AND char_length(title) <= 255)
);

DROP TRIGGER IF EXISTS trigger_gists_updated_at ON gists;
CREATE TRIGGER trigger_gists_updated_at
    BEFORE UPDATE ON gists
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

CREATE OR REPLACE FUNCTION increment_gist_version()
RETURNS TRIGGER AS $$
BEGIN
    NEW.version := OLD.version + 1;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trigger_gists_version ON gists;
CREATE TRIGGER trigger_gists_version
    BEFORE UPDATE ON gists
    FOR EACH ROW
    WHEN (
        OLD.title IS DISTINCT FROM NEW.title OR
        OLD.description IS DISTINCT FROM NEW.description OR
        OLD.content IS DISTINCT FROM NEW.content OR
        OLD.language IS DISTINCT FROM NEW.language
    )
    EXECUTE FUNCTION increment_gist_version();

CREATE INDEX IF NOT EXISTS idx_gists_owner ON gists(owner_id);
CREATE INDEX IF NOT EXISTS idx_gists_visibility ON gists(visibility);
CREATE INDEX IF NOT EXISTS idx_gists_updated ON gists(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_gists_fork_of ON gists(fork_of);
CREATE INDEX IF NOT EXISTS idx_gists_language ON gists(language);

CREATE INDEX IF NOT EXISTS idx_gists_search ON gists USING gin(
    to_tsvector('english', coalesce(title, '') || ' ' || coalesce(description, '') || ' ' || coalesce(content, ''))
);

CREATE TABLE IF NOT EXISTS gist_group_access (
    gist_id UUID NOT NULL REFERENCES gists(id) ON DELETE CASCADE,
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    granted_at TIMESTAMPTZ DEFAULT NOW(),
    granted_by UUID REFERENCES users(id) ON DELETE SET NULL,
    PRIMARY KEY (gist_id, group_id)
);

CREATE INDEX IF NOT EXISTS idx_gist_group_access_gist ON gist_group_access(gist_id);
CREATE INDEX IF NOT EXISTS idx_gist_group_access_group ON gist_group_access(group_id);

CREATE TABLE IF NOT EXISTS gist_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    gist_id UUID NOT NULL REFERENCES gists(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    title VARCHAR(255) NOT NULL,
    description TEXT,
    language gist_language NOT NULL,
    content TEXT NOT NULL,
    change_type gist_change_type NOT NULL,
    changed_by UUID REFERENCES users(id) ON DELETE SET NULL,
    changed_at TIMESTAMPTZ DEFAULT NOW(),
    change_reason TEXT,
    CONSTRAINT unique_gist_version UNIQUE (gist_id, version)
);

CREATE INDEX IF NOT EXISTS idx_gist_versions_gist ON gist_versions(gist_id, version DESC);

CREATE TABLE IF NOT EXISTS gist_tags (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(50) NOT NULL UNIQUE,
    usage_count INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT valid_tag_name CHECK (
        char_length(name) >= 1 AND
        char_length(name) <= 50 AND
        name ~ '^[a-z0-9][a-z0-9-]*$'
    )
);

CREATE INDEX IF NOT EXISTS idx_gist_tags_name ON gist_tags(name);
CREATE INDEX IF NOT EXISTS idx_gist_tags_usage ON gist_tags(usage_count DESC);

CREATE TABLE IF NOT EXISTS gist_tag_associations (
    gist_id UUID NOT NULL REFERENCES gists(id) ON DELETE CASCADE,
    tag_id UUID NOT NULL REFERENCES gist_tags(id) ON DELETE CASCADE,
    PRIMARY KEY (gist_id, tag_id)
);

CREATE INDEX IF NOT EXISTS idx_gist_tag_associations_gist ON gist_tag_associations(gist_id);
CREATE INDEX IF NOT EXISTS idx_gist_tag_associations_tag ON gist_tag_associations(tag_id);

CREATE OR REPLACE FUNCTION update_gist_tag_usage_count()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        UPDATE gist_tags SET usage_count = usage_count + 1 WHERE id = NEW.tag_id;
        RETURN NEW;
    ELSIF TG_OP = 'DELETE' THEN
        UPDATE gist_tags SET usage_count = usage_count - 1 WHERE id = OLD.tag_id;
        RETURN OLD;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trigger_gist_tag_usage ON gist_tag_associations;
CREATE TRIGGER trigger_gist_tag_usage
    AFTER INSERT OR DELETE ON gist_tag_associations
    FOR EACH ROW
    EXECUTE FUNCTION update_gist_tag_usage_count();

CREATE TABLE IF NOT EXISTS gist_stars (
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    gist_id UUID NOT NULL REFERENCES gists(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (user_id, gist_id)
);

CREATE INDEX IF NOT EXISTS idx_gist_stars_user ON gist_stars(user_id);
CREATE INDEX IF NOT EXISTS idx_gist_stars_gist ON gist_stars(gist_id);

CREATE OR REPLACE FUNCTION can_view_gist(p_user_id UUID, p_gist_id UUID)
RETURNS BOOLEAN AS $$
DECLARE
    v_visibility gist_visibility;
    v_owner_id UUID;
    v_has_group_access BOOLEAN;
BEGIN
    SELECT visibility, owner_id INTO v_visibility, v_owner_id
    FROM gists WHERE id = p_gist_id;

    IF NOT FOUND THEN
        RETURN FALSE;
    END IF;

    IF v_owner_id = p_user_id THEN
        RETURN TRUE;
    END IF;

    CASE v_visibility
        WHEN 'public' THEN
            RETURN TRUE;
        WHEN 'group' THEN
            SELECT EXISTS (
                SELECT 1
                FROM gist_group_access gga
                JOIN user_groups ug ON ug.group_id = gga.group_id
                WHERE gga.gist_id = p_gist_id AND ug.user_id = p_user_id
            ) INTO v_has_group_access;
            RETURN v_has_group_access;
        WHEN 'private' THEN
            RETURN FALSE;
        ELSE
            RETURN FALSE;
    END CASE;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION get_gist_star_count(p_gist_id UUID)
RETURNS INTEGER AS $$
BEGIN
    RETURN (SELECT COUNT(*) FROM gist_stars WHERE gist_id = p_gist_id);
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- SCHEDULER SCHEMA
-- ============================================================================

DO $$ BEGIN
    CREATE TYPE job_type AS ENUM (
        'pipeline', 'ingestion', 'query', 'script', 'fusion_compaction'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

DO $$ BEGIN
    CREATE TYPE job_status AS ENUM (
        'enabled', 'paused', 'disabled'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

DO $$ BEGIN
    CREATE TYPE execution_status AS ENUM (
        'pending', 'running', 'success', 'failed', 'cancelled', 'timeout'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

DO $$ BEGIN
    CREATE TYPE trigger_type AS ENUM (
        'scheduled', 'manual', 'dependency', 'api'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Main scheduled jobs table
CREATE TABLE IF NOT EXISTS scheduled_jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    description TEXT,
    job_type job_type NOT NULL,
    cron_expression VARCHAR(100) NOT NULL,
    timezone VARCHAR(100) NOT NULL DEFAULT 'UTC',
    config JSONB NOT NULL DEFAULT '{}',
    status job_status NOT NULL DEFAULT 'enabled',
    max_runtime_seconds INTEGER DEFAULT 3600,
    retry_count INTEGER DEFAULT 0,
    retry_delay_seconds INTEGER DEFAULT 60,
    timeout_seconds INTEGER DEFAULT 3600,
    tags TEXT[] DEFAULT '{}',
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    worker_pool_id UUID,  -- FK to worker_pools added after that table is created
    execution_mode VARCHAR(20) NOT NULL DEFAULT 'local',
    next_run_at TIMESTAMPTZ,
    last_run_at TIMESTAMPTZ,
    last_run_status execution_status,
    run_count INTEGER DEFAULT 0,
    success_count INTEGER DEFAULT 0,
    failure_count INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT valid_job_name CHECK (char_length(name) >= 1 AND char_length(name) <= 255),
    CONSTRAINT valid_cron_expression CHECK (char_length(cron_expression) >= 9),
    CONSTRAINT valid_retry_count CHECK (retry_count >= 0 AND retry_count <= 10),
    CONSTRAINT valid_timeout CHECK (timeout_seconds > 0 AND timeout_seconds <= 86400)
);

DROP TRIGGER IF EXISTS trigger_scheduled_jobs_updated_at ON scheduled_jobs;
CREATE TRIGGER trigger_scheduled_jobs_updated_at
    BEFORE UPDATE ON scheduled_jobs
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_status ON scheduled_jobs(status);
CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_job_type ON scheduled_jobs(job_type);
CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_next_run ON scheduled_jobs(next_run_at) WHERE status = 'enabled';
CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_owner ON scheduled_jobs(owner_id);
CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_tags ON scheduled_jobs USING GIN(tags);

-- Job execution history
CREATE TABLE IF NOT EXISTS job_executions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    job_id UUID NOT NULL REFERENCES scheduled_jobs(id) ON DELETE CASCADE,
    status execution_status NOT NULL DEFAULT 'pending',
    trigger_type trigger_type NOT NULL DEFAULT 'scheduled',
    triggered_by UUID REFERENCES users(id) ON DELETE SET NULL,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    duration_ms INTEGER,
    output JSONB DEFAULT '{}',
    error_message TEXT,
    logs TEXT,
    retry_attempt INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_job_executions_job_id ON job_executions(job_id);
CREATE INDEX IF NOT EXISTS idx_job_executions_status ON job_executions(status);
CREATE INDEX IF NOT EXISTS idx_job_executions_created ON job_executions(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_job_executions_job_status ON job_executions(job_id, status);
CREATE INDEX IF NOT EXISTS idx_job_executions_created_at_range ON job_executions USING BRIN(created_at);

-- Job dependencies (for DAG-based scheduling - Phase 3)
CREATE TABLE IF NOT EXISTS job_dependencies (
    id SERIAL PRIMARY KEY,
    job_id UUID NOT NULL REFERENCES scheduled_jobs(id) ON DELETE CASCADE,
    depends_on_job_id UUID NOT NULL REFERENCES scheduled_jobs(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT unique_job_dependency UNIQUE (job_id, depends_on_job_id),
    CONSTRAINT no_self_dependency CHECK (job_id != depends_on_job_id)
);

CREATE INDEX IF NOT EXISTS idx_job_dependencies_job ON job_dependencies(job_id);
CREATE INDEX IF NOT EXISTS idx_job_dependencies_depends_on ON job_dependencies(depends_on_job_id);

-- Global scheduler state
CREATE TABLE IF NOT EXISTS scheduler_state (
    id INTEGER PRIMARY KEY DEFAULT 1,
    is_paused BOOLEAN DEFAULT FALSE,
    paused_at TIMESTAMPTZ,
    paused_by UUID REFERENCES users(id) ON DELETE SET NULL,
    pause_reason TEXT,
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT singleton CHECK (id = 1)
);

-- Initialize scheduler state singleton
INSERT INTO scheduler_state (id, is_paused) VALUES (1, FALSE) ON CONFLICT (id) DO NOTHING;

-- Scheduler comments
COMMENT ON TABLE scheduled_jobs IS 'Scheduled job definitions with cron expressions and configuration';
COMMENT ON TABLE job_executions IS 'Execution history for scheduled jobs';
COMMENT ON TABLE job_dependencies IS 'DAG dependencies between jobs (job waits for depends_on_job to complete)';
COMMENT ON TABLE scheduler_state IS 'Global scheduler state (singleton row)';

-- ============================================================================
-- DRAMATIQ QUEUE (for background job execution)
-- ============================================================================

-- Queue status enum
DO $$ BEGIN
    CREATE TYPE queue_status AS ENUM (
        'pending', 'running', 'completed', 'failed', 'cancelled'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Dramatiq task queue table (PostgreSQL-backed message broker)
CREATE TABLE IF NOT EXISTS dramatiq_queue (
    id BIGSERIAL PRIMARY KEY,
    queue_name VARCHAR(255) NOT NULL DEFAULT 'default',
    message_id UUID NOT NULL UNIQUE DEFAULT gen_random_uuid(),
    message_data JSONB NOT NULL,
    status queue_status NOT NULL DEFAULT 'pending',
    priority INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    scheduled_at TIMESTAMPTZ DEFAULT NOW(),
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    retries INTEGER DEFAULT 0,
    max_retries INTEGER DEFAULT 3,
    error_message TEXT,
    worker_id VARCHAR(255)
);

DROP TRIGGER IF EXISTS trigger_dramatiq_queue_updated_at ON dramatiq_queue;
CREATE TRIGGER trigger_dramatiq_queue_updated_at
    BEFORE UPDATE ON dramatiq_queue
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- Indexes for efficient queue operations
CREATE INDEX IF NOT EXISTS idx_dramatiq_queue_pending ON dramatiq_queue(queue_name, priority DESC, scheduled_at)
    WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS idx_dramatiq_queue_status ON dramatiq_queue(status);
CREATE INDEX IF NOT EXISTS idx_dramatiq_queue_message_id ON dramatiq_queue(message_id);
CREATE INDEX IF NOT EXISTS idx_dramatiq_queue_worker ON dramatiq_queue(worker_id) WHERE status = 'running';
CREATE INDEX IF NOT EXISTS idx_dramatiq_queue_created_at_range ON dramatiq_queue USING BRIN(created_at);

COMMENT ON TABLE dramatiq_queue IS 'Dramatiq task queue backed by PostgreSQL for background job execution';

-- ============================================================================
-- WORKER POOLS SCHEMA (Scheduler Phase 3)
-- ============================================================================

-- Worker pool definitions
CREATE TABLE IF NOT EXISTS worker_pools (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL UNIQUE,
    description TEXT,
    queue_name VARCHAR(255) NOT NULL,
    max_workers INTEGER NOT NULL DEFAULT 10,
    max_concurrent_jobs INTEGER NOT NULL DEFAULT 5,
    is_default BOOLEAN NOT NULL DEFAULT FALSE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

DROP TRIGGER IF EXISTS trigger_worker_pools_updated_at ON worker_pools;
CREATE TRIGGER trigger_worker_pools_updated_at
    BEFORE UPDATE ON worker_pools
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

CREATE INDEX IF NOT EXISTS idx_worker_pools_name ON worker_pools(name);
CREATE INDEX IF NOT EXISTS idx_worker_pools_default ON worker_pools(is_default) WHERE is_default = TRUE;

-- Worker status enum
DO $$ BEGIN
    CREATE TYPE worker_status AS ENUM (
        'starting', 'running', 'idle', 'busy', 'stopping', 'stopped', 'unhealthy'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Registered workers
CREATE TABLE IF NOT EXISTS workers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    pool_id UUID NOT NULL REFERENCES worker_pools(id) ON DELETE CASCADE,
    worker_id VARCHAR(255) NOT NULL,
    hostname VARCHAR(255) NOT NULL,
    pid INTEGER,
    status worker_status NOT NULL DEFAULT 'starting',
    current_job_id UUID,
    jobs_processed INTEGER NOT NULL DEFAULT 0,
    jobs_failed INTEGER NOT NULL DEFAULT 0,
    last_heartbeat TIMESTAMPTZ DEFAULT NOW(),
    started_at TIMESTAMPTZ DEFAULT NOW(),
    stopped_at TIMESTAMPTZ,
    metadata JSONB NOT NULL DEFAULT '{}',
    UNIQUE(pool_id, worker_id)
);

CREATE INDEX IF NOT EXISTS idx_workers_pool ON workers(pool_id);
CREATE INDEX IF NOT EXISTS idx_workers_status ON workers(status);
CREATE INDEX IF NOT EXISTS idx_workers_heartbeat ON workers(last_heartbeat);

COMMENT ON TABLE worker_pools IS 'Worker pool definitions for job execution';
COMMENT ON TABLE workers IS 'Registered worker instances with heartbeat tracking';

-- Default worker pool
INSERT INTO worker_pools (id, name, description, queue_name, is_default)
VALUES ('a0000000-0000-0000-0000-000000000001'::UUID, 'Default', 'Default worker pool for all job types', 'scheduler', TRUE)
ON CONFLICT (id) DO NOTHING;

-- Add deferred FK from scheduled_jobs.worker_pool_id -> worker_pools.id
DO $$ BEGIN
    ALTER TABLE scheduled_jobs
        ADD CONSTRAINT fk_scheduled_jobs_worker_pool
        FOREIGN KEY (worker_pool_id) REFERENCES worker_pools(id) ON DELETE SET NULL;
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_worker_pool ON scheduled_jobs(worker_pool_id);

-- ============================================================================
-- REACTOR SCHEMA (Remote Execution)
-- ============================================================================

-- Reactor status enum
DO $$ BEGIN
    CREATE TYPE reactor_status AS ENUM (
        'active', 'draining', 'offline', 'unhealthy'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Reactor registry
CREATE TABLE IF NOT EXISTS reactors (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    reactor_id VARCHAR(255) UNIQUE NOT NULL,
    name VARCHAR(255) NOT NULL,
    endpoint VARCHAR(500) NOT NULL,
    status reactor_status NOT NULL DEFAULT 'active',
    capabilities JSONB NOT NULL DEFAULT '{}',
    version VARCHAR(50),

    -- Health tracking
    last_heartbeat_at TIMESTAMPTZ,
    current_jobs INTEGER DEFAULT 0,
    memory_used_mb INTEGER,
    cpu_percent NUMERIC(5,2),

    -- Stats
    jobs_completed INTEGER DEFAULT 0,
    jobs_failed INTEGER DEFAULT 0,
    consecutive_failures INTEGER DEFAULT 0,

    -- API token for this reactor
    api_token VARCHAR(255),

    -- Metadata
    registered_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

DROP TRIGGER IF EXISTS trigger_reactors_updated_at ON reactors;
CREATE TRIGGER trigger_reactors_updated_at
    BEFORE UPDATE ON reactors
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

CREATE INDEX IF NOT EXISTS idx_reactors_status ON reactors(status);
CREATE INDEX IF NOT EXISTS idx_reactors_heartbeat ON reactors(last_heartbeat_at);
CREATE INDEX IF NOT EXISTS idx_reactors_reactor_id ON reactors(reactor_id);

-- Workload status enum
DO $$ BEGIN
    CREATE TYPE workload_status AS ENUM (
        'pending', 'dispatched', 'running', 'success', 'failed', 'timeout', 'cancelled'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Workload tracking
CREATE TABLE IF NOT EXISTS workloads (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workload_id VARCHAR(255) UNIQUE NOT NULL,
    execution_id UUID REFERENCES job_executions(id) ON DELETE SET NULL,
    reactor_id UUID REFERENCES reactors(id) ON DELETE SET NULL,

    status workload_status NOT NULL DEFAULT 'pending',

    -- Workload definition
    job_type VARCHAR(50) NOT NULL,
    priority VARCHAR(20) DEFAULT 'normal',
    input JSONB NOT NULL,
    operations JSONB NOT NULL DEFAULT '[]',
    output JSONB NOT NULL DEFAULT '{}',

    -- Timing
    created_at TIMESTAMPTZ DEFAULT NOW(),
    dispatched_at TIMESTAMPTZ,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    timeout_at TIMESTAMPTZ,
    duration_ms INTEGER,

    -- Results
    result JSONB,
    error JSONB,
    metrics JSONB,

    -- Progress
    progress_percent INTEGER DEFAULT 0,
    rows_processed BIGINT DEFAULT 0,
    current_operation VARCHAR(100),

    -- Retry tracking
    retry_count INTEGER DEFAULT 0,
    max_retries INTEGER DEFAULT 3,
    last_error VARCHAR(500)
);

CREATE INDEX IF NOT EXISTS idx_workloads_status ON workloads(status);
CREATE INDEX IF NOT EXISTS idx_workloads_reactor ON workloads(reactor_id);
CREATE INDEX IF NOT EXISTS idx_workloads_execution ON workloads(execution_id);
CREATE INDEX IF NOT EXISTS idx_workloads_timeout ON workloads(timeout_at) WHERE status IN ('dispatched', 'running');
CREATE INDEX IF NOT EXISTS idx_workloads_created_at ON workloads USING BRIN(created_at);

COMMENT ON TABLE reactors IS 'Registry of remote reactor services for distributed workload execution';
COMMENT ON TABLE workloads IS 'Workload packages dispatched to reactors with progress and result tracking';

-- ============================================================================
-- SEED DATA
-- ============================================================================

-- Default feature flags
INSERT INTO feature_flags (flag_key, enabled, description) VALUES
    ('dark_mode', TRUE, 'Enable dark mode UI theme'),
    ('experimental_features', FALSE, 'Enable experimental features'),
    ('maintenance_mode', FALSE, 'Put the application in maintenance mode'),
    ('api_rate_limiting', TRUE, 'Enable API rate limiting'),
    ('auth_enabled', FALSE, 'Enable authentication and RBAC'),
    ('dev_super_admin_bypass', FALSE, 'DEV ONLY: Skip API token validation, treat all requests as super admin'),
    ('gists_enabled', FALSE, 'Enable the Gists module'),
    ('scheduler_enabled', TRUE, 'Enable the Scheduler module'),
    ('terminal_enabled', FALSE, 'Enable the Terminal module (browser-based shell with Claude CLI)'),
    ('arrow_export_enabled', FALSE, 'Export datasets to Arrow format')
ON CONFLICT (flag_key) DO NOTHING;

-- Infrastructure module mode: 'disabled' | 'docker' | 'k8s'
-- Replaces the legacy infrastructure_enabled boolean flag. 'docker' selects the
-- Compose-era container monitoring routes; 'k8s' selects the Kubernetes routes.
INSERT INTO app_config (config_key, config_value, description) VALUES
    ('infrastructure_mode', '"disabled"'::JSONB, 'Infrastructure module backend: disabled | docker | k8s')
ON CONFLICT (config_key, environment) DO NOTHING;

-- Default roles
INSERT INTO roles (id, name, description, is_default) VALUES
    ('a0000001-0000-0000-0000-000000000001'::UUID, 'Data Engineer', 'Full access to all AI datalake features', FALSE),
    ('a0000001-0000-0000-0000-000000000002'::UUID, 'Business Analyst', 'Read access to catalog and query, full access to BI', FALSE),
    ('a0000001-0000-0000-0000-000000000003'::UUID, 'Data Scientist', 'Read/write access to wrangling, ingestion, and query; read access to catalog and BI', FALSE),
    ('a0000001-0000-0000-0000-000000000004'::UUID, 'Viewer', 'Read-only access to catalog and query results', TRUE)
ON CONFLICT (id) DO NOTHING;

-- Data Engineer permissions
INSERT INTO role_permissions (role_id, module, access) VALUES
    ('a0000001-0000-0000-0000-000000000001'::UUID, 'catalog', 'contributor'),
    ('a0000001-0000-0000-0000-000000000001'::UUID, 'ingestion', 'contributor'),
    ('a0000001-0000-0000-0000-000000000001'::UUID, 'wrangling', 'contributor'),
    ('a0000001-0000-0000-0000-000000000001'::UUID, 'query', 'contributor'),
    ('a0000001-0000-0000-0000-000000000001'::UUID, 'bi', 'contributor'),
    ('a0000001-0000-0000-0000-000000000001'::UUID, 'logs', 'reader'),
    ('a0000001-0000-0000-0000-000000000001'::UUID, 'scheduler', 'contributor'),
    ('a0000001-0000-0000-0000-000000000001'::UUID, 'configurations', 'contributor'),
    ('a0000001-0000-0000-0000-000000000001'::UUID, 'user_management', 'none')
ON CONFLICT DO NOTHING;

-- Business Analyst permissions
INSERT INTO role_permissions (role_id, module, access) VALUES
    ('a0000001-0000-0000-0000-000000000002'::UUID, 'catalog', 'reader'),
    ('a0000001-0000-0000-0000-000000000002'::UUID, 'ingestion', 'none'),
    ('a0000001-0000-0000-0000-000000000002'::UUID, 'wrangling', 'none'),
    ('a0000001-0000-0000-0000-000000000002'::UUID, 'query', 'reader'),
    ('a0000001-0000-0000-0000-000000000002'::UUID, 'bi', 'contributor'),
    ('a0000001-0000-0000-0000-000000000002'::UUID, 'logs', 'none'),
    ('a0000001-0000-0000-0000-000000000002'::UUID, 'scheduler', 'none'),
    ('a0000001-0000-0000-0000-000000000002'::UUID, 'configurations', 'none'),
    ('a0000001-0000-0000-0000-000000000002'::UUID, 'user_management', 'none')
ON CONFLICT DO NOTHING;

-- Data Scientist permissions
INSERT INTO role_permissions (role_id, module, access) VALUES
    ('a0000001-0000-0000-0000-000000000003'::UUID, 'catalog', 'reader'),
    ('a0000001-0000-0000-0000-000000000003'::UUID, 'ingestion', 'contributor'),
    ('a0000001-0000-0000-0000-000000000003'::UUID, 'wrangling', 'contributor'),
    ('a0000001-0000-0000-0000-000000000003'::UUID, 'query', 'contributor'),
    ('a0000001-0000-0000-0000-000000000003'::UUID, 'bi', 'reader'),
    ('a0000001-0000-0000-0000-000000000003'::UUID, 'logs', 'none'),
    ('a0000001-0000-0000-0000-000000000003'::UUID, 'scheduler', 'none'),
    ('a0000001-0000-0000-0000-000000000003'::UUID, 'configurations', 'none'),
    ('a0000001-0000-0000-0000-000000000003'::UUID, 'user_management', 'none')
ON CONFLICT DO NOTHING;

-- Viewer permissions
INSERT INTO role_permissions (role_id, module, access) VALUES
    ('a0000001-0000-0000-0000-000000000004'::UUID, 'catalog', 'reader'),
    ('a0000001-0000-0000-0000-000000000004'::UUID, 'ingestion', 'none'),
    ('a0000001-0000-0000-0000-000000000004'::UUID, 'wrangling', 'none'),
    ('a0000001-0000-0000-0000-000000000004'::UUID, 'query', 'reader'),
    ('a0000001-0000-0000-0000-000000000004'::UUID, 'bi', 'reader'),
    ('a0000001-0000-0000-0000-000000000004'::UUID, 'logs', 'none'),
    ('a0000001-0000-0000-0000-000000000004'::UUID, 'scheduler', 'none'),
    ('a0000001-0000-0000-0000-000000000004'::UUID, 'configurations', 'none'),
    ('a0000001-0000-0000-0000-000000000004'::UUID, 'user_management', 'none')
ON CONFLICT DO NOTHING;

-- Default BI templates
INSERT INTO bi_templates (id, name, description, category, dashboard_config, tags) VALUES
    (
        'b0000001-0000-0000-0000-000000000001'::UUID,
        'Blank Dashboard',
        'Start with an empty canvas',
        'starter',
        '{"charts": [], "settings": {"refreshInterval": 0, "theme": "system"}}',
        ARRAY['starter', 'blank']
    ),
    (
        'b0000001-0000-0000-0000-000000000002'::UUID,
        'Sales Overview',
        'Track sales metrics with KPIs, trends, and breakdowns',
        'business',
        '{"charts": [{"type": "kpi", "name": "Total Revenue", "position": {"x": 0, "y": 0, "w": 3, "h": 2}}], "settings": {"refreshInterval": 300, "theme": "system"}}',
        ARRAY['sales', 'business', 'kpi']
    ),
    (
        'b0000001-0000-0000-0000-000000000003'::UUID,
        'Data Quality Monitor',
        'Monitor data quality metrics and issues',
        'data',
        '{"charts": [{"type": "gauge", "name": "Overall Quality Score", "position": {"x": 0, "y": 0, "w": 4, "h": 3}}], "settings": {"refreshInterval": 60, "theme": "system"}}',
        ARRAY['data', 'quality', 'monitoring']
    )
ON CONFLICT (id) DO NOTHING;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE app_config IS 'Stores application configuration with versioning support';
COMMENT ON TABLE config_history IS 'Audit trail of all configuration changes';
COMMENT ON TABLE audit_log IS 'General audit log for tracking all system changes';
COMMENT ON TABLE feature_flags IS 'Simple feature flag toggles';
COMMENT ON TABLE roles IS 'Application roles (personas) with associated permissions';
COMMENT ON TABLE role_permissions IS 'Module access permissions for each role';
COMMENT ON TABLE users IS 'Application users linked to Supabase auth';
COMMENT ON TABLE groups IS 'User groups for team-based permissions';
COMMENT ON TABLE group_permissions IS 'Module access permissions for each group';
COMMENT ON TABLE user_groups IS 'Many-to-many relationship between users and groups';
COMMENT ON TABLE service_accounts IS 'API key-based service accounts for programmatic access';
COMMENT ON TABLE service_account_permissions IS 'Module access permissions for service accounts';
COMMENT ON TABLE auth_audit_log IS 'Security audit trail for authentication events';
COMMENT ON TABLE bi_dashboards IS 'BI dashboard definitions with layout and settings';
COMMENT ON TABLE bi_dashboard_versions IS 'Version history for dashboard changes';
COMMENT ON TABLE bi_charts IS 'Chart definitions within dashboards';
COMMENT ON TABLE bi_templates IS 'Pre-built dashboard templates';
COMMENT ON TABLE gists IS 'Main gists table storing code snippets with visibility control';
COMMENT ON TABLE gist_group_access IS 'Many-to-many mapping of gists to groups for group visibility';
COMMENT ON TABLE gist_versions IS 'Version history for gists with content snapshots';
COMMENT ON TABLE gist_tags IS 'Normalized tags for gist organization';
COMMENT ON TABLE gist_tag_associations IS 'Many-to-many mapping of gists to tags';
COMMENT ON TABLE gist_stars IS 'User favorites/stars for gists';
