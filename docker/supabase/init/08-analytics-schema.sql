-- Analytics Module Schema
-- Adds query caching, sharing, permissions, and usage logging
-- Run against the Supabase PostgreSQL database (port 5433)

SET search_path TO public;

-- ============================================================================
-- QUERY CACHE METADATA
-- ============================================================================

-- Cache entry metadata (actual cached data stored in Valkey)
CREATE TABLE IF NOT EXISTS analytics_cache_entries (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    query_hash VARCHAR(64) UNIQUE NOT NULL,
    dashboard_id UUID REFERENCES bi_dashboards(id) ON DELETE SET NULL,
    chart_id UUID REFERENCES bi_charts(id) ON DELETE SET NULL,
    table_identifiers JSONB DEFAULT '[]',
    created_at TIMESTAMPTZ DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL,
    hit_count INTEGER DEFAULT 0,
    last_hit_at TIMESTAMPTZ,
    data_size_bytes INTEGER
);

CREATE INDEX IF NOT EXISTS idx_analytics_cache_query_hash ON analytics_cache_entries(query_hash);
CREATE INDEX IF NOT EXISTS idx_analytics_cache_dashboard ON analytics_cache_entries(dashboard_id);
CREATE INDEX IF NOT EXISTS idx_analytics_cache_chart ON analytics_cache_entries(chart_id);
CREATE INDEX IF NOT EXISTS idx_analytics_cache_expires ON analytics_cache_entries(expires_at);
CREATE INDEX IF NOT EXISTS idx_analytics_cache_tables ON analytics_cache_entries USING GIN(table_identifiers);

-- ============================================================================
-- SHARE LINKS
-- ============================================================================

-- Share link access type enum
DO $$ BEGIN
    CREATE TYPE share_access_type AS ENUM ('view', 'interact', 'embed');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Share links for dashboards and charts
CREATE TABLE IF NOT EXISTS analytics_share_links (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dashboard_id UUID REFERENCES bi_dashboards(id) ON DELETE CASCADE,
    chart_id UUID REFERENCES bi_charts(id) ON DELETE CASCADE,
    token VARCHAR(64) UNIQUE NOT NULL,
    access_type share_access_type DEFAULT 'view',
    password_hash VARCHAR(255),
    expires_at TIMESTAMPTZ,
    allowed_filters JSONB DEFAULT '[]',
    view_count INTEGER DEFAULT 0,
    created_by VARCHAR(100),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT share_target_check CHECK (
        (dashboard_id IS NOT NULL AND chart_id IS NULL) OR
        (dashboard_id IS NULL AND chart_id IS NOT NULL)
    )
);

CREATE INDEX IF NOT EXISTS idx_analytics_share_token ON analytics_share_links(token);
CREATE INDEX IF NOT EXISTS idx_analytics_share_dashboard ON analytics_share_links(dashboard_id);
CREATE INDEX IF NOT EXISTS idx_analytics_share_chart ON analytics_share_links(chart_id);
CREATE INDEX IF NOT EXISTS idx_analytics_share_expires ON analytics_share_links(expires_at) WHERE expires_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_analytics_share_created_by ON analytics_share_links(created_by);

-- ============================================================================
-- DASHBOARD GBAC PERMISSIONS
-- ============================================================================

-- Dashboard access level enum
DO $$ BEGIN
    CREATE TYPE dashboard_access_level AS ENUM ('reader', 'contributor');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Dashboard group access (GBAC)
CREATE TABLE IF NOT EXISTS dashboard_group_access (
    dashboard_id UUID NOT NULL REFERENCES bi_dashboards(id) ON DELETE CASCADE,
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    access_level dashboard_access_level DEFAULT 'reader',
    granted_by VARCHAR(100),
    granted_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (dashboard_id, group_id)
);

CREATE INDEX IF NOT EXISTS idx_dashboard_group_access_dashboard ON dashboard_group_access(dashboard_id);
CREATE INDEX IF NOT EXISTS idx_dashboard_group_access_group ON dashboard_group_access(group_id);

-- ============================================================================
-- USAGE LOGGING
-- ============================================================================

-- Usage event type enum
DO $$ BEGIN
    CREATE TYPE analytics_event_type AS ENUM (
        'view_dashboard', 'view_chart', 'execute_query',
        'export_csv', 'export_excel', 'share_create',
        'share_view', 'filter_apply', 'cache_hit', 'cache_miss'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Usage log for analytics of analytics
CREATE TABLE IF NOT EXISTS analytics_usage_log (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    event_type analytics_event_type NOT NULL,
    dashboard_id UUID REFERENCES bi_dashboards(id) ON DELETE SET NULL,
    chart_id UUID REFERENCES bi_charts(id) ON DELETE SET NULL,
    user_id VARCHAR(100),
    session_id VARCHAR(100),
    metadata JSONB DEFAULT '{}',
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_analytics_usage_event ON analytics_usage_log(event_type);
CREATE INDEX IF NOT EXISTS idx_analytics_usage_dashboard ON analytics_usage_log(dashboard_id);
CREATE INDEX IF NOT EXISTS idx_analytics_usage_chart ON analytics_usage_log(chart_id);
CREATE INDEX IF NOT EXISTS idx_analytics_usage_user ON analytics_usage_log(user_id);
CREATE INDEX IF NOT EXISTS idx_analytics_usage_created ON analytics_usage_log(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_analytics_usage_created_range ON analytics_usage_log USING BRIN(created_at);

-- ============================================================================
-- HELPER FUNCTIONS
-- ============================================================================

-- Check if user has access to dashboard (via GBAC)
CREATE OR REPLACE FUNCTION has_dashboard_access(
    p_user_id UUID,
    p_dashboard_id UUID,
    p_required_level dashboard_access_level DEFAULT 'reader'
)
RETURNS BOOLEAN AS $$
DECLARE
    v_is_owner BOOLEAN;
    v_is_public BOOLEAN;
    v_is_super_admin BOOLEAN;
    v_group_access dashboard_access_level;
BEGIN
    -- Check if dashboard is public
    SELECT is_public INTO v_is_public
    FROM bi_dashboards WHERE id = p_dashboard_id;

    IF v_is_public AND p_required_level = 'reader' THEN
        RETURN TRUE;
    END IF;

    -- Check if user is super admin
    SELECT is_super_admin INTO v_is_super_admin
    FROM users WHERE id = p_user_id;

    IF v_is_super_admin THEN
        RETURN TRUE;
    END IF;

    -- Check if user is owner
    SELECT EXISTS(
        SELECT 1 FROM bi_dashboards
        WHERE id = p_dashboard_id AND owner_id = p_user_id::TEXT
    ) INTO v_is_owner;

    IF v_is_owner THEN
        RETURN TRUE;
    END IF;

    -- Check group access
    SELECT MAX(dga.access_level) INTO v_group_access
    FROM dashboard_group_access dga
    JOIN user_groups ug ON ug.group_id = dga.group_id
    WHERE dga.dashboard_id = p_dashboard_id AND ug.user_id = p_user_id;

    IF v_group_access IS NULL THEN
        RETURN FALSE;
    END IF;

    CASE p_required_level
        WHEN 'reader' THEN RETURN v_group_access IN ('reader', 'contributor');
        WHEN 'contributor' THEN RETURN v_group_access = 'contributor';
        ELSE RETURN FALSE;
    END CASE;
END;
$$ LANGUAGE plpgsql;

-- Increment share view count
CREATE OR REPLACE FUNCTION increment_share_view_count(p_token VARCHAR(64))
RETURNS VOID AS $$
BEGIN
    UPDATE analytics_share_links
    SET view_count = view_count + 1
    WHERE token = p_token;
END;
$$ LANGUAGE plpgsql;

-- Increment cache hit count
CREATE OR REPLACE FUNCTION increment_cache_hit_count(p_query_hash VARCHAR(64))
RETURNS VOID AS $$
BEGIN
    UPDATE analytics_cache_entries
    SET hit_count = hit_count + 1, last_hit_at = NOW()
    WHERE query_hash = p_query_hash;
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- FEATURE FLAG
-- ============================================================================

INSERT INTO feature_flags (flag_key, enabled, description)
VALUES ('analytics_enabled', true, 'Enable analytics module (caching, sharing, exports)')
ON CONFLICT (flag_key) DO NOTHING;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE analytics_cache_entries IS 'Metadata for cached query results (actual data in Valkey)';
COMMENT ON TABLE analytics_share_links IS 'Public share links for dashboards and charts';
COMMENT ON TABLE dashboard_group_access IS 'Group-based access control for dashboards';
COMMENT ON TABLE analytics_usage_log IS 'Usage analytics for the analytics module';
