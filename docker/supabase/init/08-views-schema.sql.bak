-- ============================================================================
-- VIEWS SCHEMA
-- Apache Iceberg Views support for Catalyst Data Platform
-- ============================================================================

SET search_path TO public;

-- View visibility enum (reuse pattern from gists)
DO $$ BEGIN
    CREATE TYPE view_visibility AS ENUM ('private', 'group', 'public');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- View change type enum
DO $$ BEGIN
    CREATE TYPE view_change_type AS ENUM ('create', 'update', 'restore');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- ============================================================================
-- MAIN VIEWS TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS views (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    view_uuid UUID NOT NULL UNIQUE DEFAULT gen_random_uuid(),  -- Iceberg view-uuid
    name VARCHAR(128) NOT NULL,
    catalog VARCHAR(128) NOT NULL,
    namespace VARCHAR(128) NOT NULL,
    description TEXT,

    -- Current state
    current_version_id INTEGER NOT NULL DEFAULT 1,
    current_schema_id INTEGER NOT NULL DEFAULT 1,

    -- Iceberg metadata location (optional S3 path)
    metadata_location TEXT,

    -- Catalyst extensions
    owner_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    visibility view_visibility NOT NULL DEFAULT 'private',

    -- Metrics
    star_count INTEGER NOT NULL DEFAULT 0,
    execution_count INTEGER NOT NULL DEFAULT 0,

    -- Timestamps
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- Constraints
    CONSTRAINT unique_view_identifier UNIQUE (catalog, namespace, name),
    CONSTRAINT valid_view_name CHECK (
        char_length(name) >= 1 AND
        char_length(name) <= 128 AND
        name ~ '^[a-z][a-z0-9_]*$'
    ),
    CONSTRAINT valid_view_catalog CHECK (
        char_length(catalog) >= 1 AND
        char_length(catalog) <= 128 AND
        catalog ~ '^[a-z][a-z0-9_]*$'
    ),
    CONSTRAINT valid_view_namespace CHECK (
        char_length(namespace) >= 1 AND
        char_length(namespace) <= 128 AND
        namespace ~ '^[a-z][a-z0-9_]*$'
    )
);

-- Trigger for updated_at
DROP TRIGGER IF EXISTS trigger_views_updated_at ON views;
CREATE TRIGGER trigger_views_updated_at
    BEFORE UPDATE ON views
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- Indexes
CREATE INDEX IF NOT EXISTS idx_views_owner ON views(owner_id);
CREATE INDEX IF NOT EXISTS idx_views_catalog_namespace ON views(catalog, namespace);
CREATE INDEX IF NOT EXISTS idx_views_visibility ON views(visibility);
CREATE INDEX IF NOT EXISTS idx_views_updated ON views(updated_at DESC);

-- Full-text search index
CREATE INDEX IF NOT EXISTS idx_views_search ON views USING gin(
    to_tsvector('english', coalesce(name, '') || ' ' || coalesce(description, ''))
);

-- ============================================================================
-- VIEW SCHEMAS TABLE (Iceberg schema format)
-- ============================================================================

CREATE TABLE IF NOT EXISTS view_schemas (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    view_id UUID NOT NULL REFERENCES views(id) ON DELETE CASCADE,
    schema_id INTEGER NOT NULL,
    schema_json JSONB NOT NULL,  -- Full Iceberg schema struct
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT unique_view_schema UNIQUE (view_id, schema_id)
);

CREATE INDEX IF NOT EXISTS idx_view_schemas_view ON view_schemas(view_id);

-- ============================================================================
-- VIEW VERSIONS TABLE (immutable)
-- ============================================================================

CREATE TABLE IF NOT EXISTS view_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    view_id UUID NOT NULL REFERENCES views(id) ON DELETE CASCADE,
    version_id INTEGER NOT NULL,
    schema_id INTEGER NOT NULL,

    -- Summary
    engine_name VARCHAR(50) NOT NULL DEFAULT 'catalyst',
    engine_version VARCHAR(20) NOT NULL DEFAULT '1.0.0',

    -- SQL representation
    sql_text TEXT NOT NULL,
    sql_dialect VARCHAR(50) NOT NULL DEFAULT 'duckdb',

    -- Defaults for unqualified references
    default_catalog VARCHAR(128),
    default_namespace VARCHAR(128),

    -- Audit
    change_type view_change_type NOT NULL DEFAULT 'create',
    created_by UUID NOT NULL REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    change_reason TEXT,

    CONSTRAINT unique_view_version UNIQUE (view_id, version_id)
);

CREATE INDEX IF NOT EXISTS idx_view_versions_view ON view_versions(view_id, version_id DESC);

-- ============================================================================
-- VIEW VERSION LOG (tracks current-version-id changes)
-- ============================================================================

CREATE TABLE IF NOT EXISTS view_version_log (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    view_id UUID NOT NULL REFERENCES views(id) ON DELETE CASCADE,
    version_id INTEGER NOT NULL,
    timestamp_ms BIGINT NOT NULL DEFAULT (EXTRACT(EPOCH FROM NOW()) * 1000)::BIGINT,
    changed_by UUID NOT NULL REFERENCES users(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_view_version_log_view_ts ON view_version_log(view_id, timestamp_ms DESC);

-- ============================================================================
-- VIEW TAGS (normalized tags for organization)
-- ============================================================================

CREATE TABLE IF NOT EXISTS view_tags (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(50) NOT NULL UNIQUE,
    usage_count INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT valid_view_tag_name CHECK (
        char_length(name) >= 1 AND
        char_length(name) <= 50 AND
        name ~ '^[a-z0-9][a-z0-9-]*$'
    )
);

CREATE INDEX IF NOT EXISTS idx_view_tags_name ON view_tags(name);
CREATE INDEX IF NOT EXISTS idx_view_tags_usage ON view_tags(usage_count DESC);

-- ============================================================================
-- VIEW TAG ASSOCIATIONS (many-to-many)
-- ============================================================================

CREATE TABLE IF NOT EXISTS view_tag_associations (
    view_id UUID NOT NULL REFERENCES views(id) ON DELETE CASCADE,
    tag_id UUID NOT NULL REFERENCES view_tags(id) ON DELETE CASCADE,
    PRIMARY KEY (view_id, tag_id)
);

CREATE INDEX IF NOT EXISTS idx_view_tag_associations_view ON view_tag_associations(view_id);
CREATE INDEX IF NOT EXISTS idx_view_tag_associations_tag ON view_tag_associations(tag_id);

-- Trigger to update tag usage count
CREATE OR REPLACE FUNCTION update_view_tag_usage_count()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        UPDATE view_tags SET usage_count = usage_count + 1 WHERE id = NEW.tag_id;
        RETURN NEW;
    ELSIF TG_OP = 'DELETE' THEN
        UPDATE view_tags SET usage_count = usage_count - 1 WHERE id = OLD.tag_id;
        RETURN OLD;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trigger_view_tag_usage ON view_tag_associations;
CREATE TRIGGER trigger_view_tag_usage
    AFTER INSERT OR DELETE ON view_tag_associations
    FOR EACH ROW
    EXECUTE FUNCTION update_view_tag_usage_count();

-- ============================================================================
-- VIEW GROUP ACCESS (when visibility = 'group')
-- ============================================================================

CREATE TABLE IF NOT EXISTS view_group_access (
    view_id UUID NOT NULL REFERENCES views(id) ON DELETE CASCADE,
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    granted_at TIMESTAMPTZ DEFAULT NOW(),
    granted_by UUID REFERENCES users(id) ON DELETE SET NULL,
    PRIMARY KEY (view_id, group_id)
);

CREATE INDEX IF NOT EXISTS idx_view_group_access_view ON view_group_access(view_id);
CREATE INDEX IF NOT EXISTS idx_view_group_access_group ON view_group_access(group_id);

-- ============================================================================
-- VIEW STARS (user favorites)
-- ============================================================================

CREATE TABLE IF NOT EXISTS view_stars (
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    view_id UUID NOT NULL REFERENCES views(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (user_id, view_id)
);

CREATE INDEX IF NOT EXISTS idx_view_stars_user ON view_stars(user_id);
CREATE INDEX IF NOT EXISTS idx_view_stars_view ON view_stars(view_id);

-- ============================================================================
-- HELPER FUNCTIONS
-- ============================================================================

-- Check if user can view a specific view
CREATE OR REPLACE FUNCTION can_view_view(p_user_id UUID, p_view_id UUID)
RETURNS BOOLEAN AS $$
DECLARE
    v_visibility view_visibility;
    v_owner_id UUID;
    v_has_group_access BOOLEAN;
BEGIN
    SELECT visibility, owner_id INTO v_visibility, v_owner_id
    FROM views WHERE id = p_view_id;

    IF NOT FOUND THEN
        RETURN FALSE;
    END IF;

    -- Owner can always view
    IF v_owner_id = p_user_id THEN
        RETURN TRUE;
    END IF;

    CASE v_visibility
        WHEN 'public' THEN
            RETURN TRUE;
        WHEN 'group' THEN
            SELECT EXISTS (
                SELECT 1
                FROM view_group_access vga
                JOIN user_groups ug ON ug.group_id = vga.group_id
                WHERE vga.view_id = p_view_id AND ug.user_id = p_user_id
            ) INTO v_has_group_access;
            RETURN v_has_group_access;
        WHEN 'private' THEN
            RETURN FALSE;
        ELSE
            RETURN FALSE;
    END CASE;
END;
$$ LANGUAGE plpgsql;

-- Get view star count
CREATE OR REPLACE FUNCTION get_view_star_count(p_view_id UUID)
RETURNS INTEGER AS $$
BEGIN
    RETURN (SELECT COUNT(*) FROM view_stars WHERE view_id = p_view_id);
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- FEATURE FLAG
-- ============================================================================

INSERT INTO feature_flags (flag_key, enabled, description) VALUES
    ('views_enabled', TRUE, 'Enable the Views module for saving SQL queries as reusable objects')
ON CONFLICT (flag_key) DO NOTHING;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE views IS 'Apache Iceberg Views - saved SQL queries as reusable objects in catalog hierarchy';
COMMENT ON TABLE view_schemas IS 'Iceberg schema definitions for views (inferred from SQL)';
COMMENT ON TABLE view_versions IS 'Immutable version history for view SQL changes';
COMMENT ON TABLE view_version_log IS 'Log of current_version_id changes for tracking version history timeline';
COMMENT ON TABLE view_tags IS 'Normalized tags for view organization and discovery';
COMMENT ON TABLE view_tag_associations IS 'Many-to-many mapping of views to tags';
COMMENT ON TABLE view_group_access IS 'Group access control for views with group visibility';
COMMENT ON TABLE view_stars IS 'User favorites/stars for views';
