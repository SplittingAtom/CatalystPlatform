-- Dashboard Collections Schema
-- Organizes dashboards into hierarchical folders with group-based access control
-- Run against the Supabase PostgreSQL database (port 5433)

SET search_path TO public;

-- ============================================================================
-- DASHBOARD COLLECTIONS (FOLDERS)
-- ============================================================================

-- Collections can be nested (parent_id references another collection)
CREATE TABLE IF NOT EXISTS dashboard_collections (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    description TEXT,
    icon VARCHAR(50) DEFAULT 'folder',
    parent_id UUID REFERENCES dashboard_collections(id) ON DELETE CASCADE,
    owner_id UUID,
    is_public BOOLEAN DEFAULT FALSE,
    position INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Indexes for common queries
CREATE INDEX IF NOT EXISTS idx_collections_parent ON dashboard_collections(parent_id);
CREATE INDEX IF NOT EXISTS idx_collections_owner ON dashboard_collections(owner_id);
CREATE INDEX IF NOT EXISTS idx_collections_position ON dashboard_collections(position);

-- ============================================================================
-- COLLECTION ITEMS (DASHBOARD MEMBERSHIPS)
-- ============================================================================

-- Many-to-many: dashboards can belong to multiple collections
CREATE TABLE IF NOT EXISTS dashboard_collection_items (
    collection_id UUID NOT NULL REFERENCES dashboard_collections(id) ON DELETE CASCADE,
    dashboard_id UUID NOT NULL REFERENCES bi_dashboards(id) ON DELETE CASCADE,
    position INTEGER DEFAULT 0,
    added_at TIMESTAMPTZ DEFAULT NOW(),
    added_by UUID,
    PRIMARY KEY (collection_id, dashboard_id)
);

-- Indexes for lookups
CREATE INDEX IF NOT EXISTS idx_collection_items_collection ON dashboard_collection_items(collection_id);
CREATE INDEX IF NOT EXISTS idx_collection_items_dashboard ON dashboard_collection_items(dashboard_id);
CREATE INDEX IF NOT EXISTS idx_collection_items_position ON dashboard_collection_items(collection_id, position);

-- ============================================================================
-- COLLECTION GROUP ACCESS (GBAC)
-- ============================================================================

-- Group-based access control for collections
CREATE TABLE IF NOT EXISTS collection_group_access (
    collection_id UUID NOT NULL REFERENCES dashboard_collections(id) ON DELETE CASCADE,
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    access_level dashboard_access_level DEFAULT 'reader',
    granted_by UUID,
    granted_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (collection_id, group_id)
);

-- Indexes
CREATE INDEX IF NOT EXISTS idx_collection_group_access_collection ON collection_group_access(collection_id);
CREATE INDEX IF NOT EXISTS idx_collection_group_access_group ON collection_group_access(group_id);

-- ============================================================================
-- HELPER FUNCTIONS
-- ============================================================================

-- Check if user has access to collection (via GBAC)
CREATE OR REPLACE FUNCTION has_collection_access(
    p_user_id UUID,
    p_collection_id UUID,
    p_required_level dashboard_access_level DEFAULT 'reader'
)
RETURNS BOOLEAN AS $$
DECLARE
    v_is_owner BOOLEAN;
    v_is_public BOOLEAN;
    v_is_super_admin BOOLEAN;
    v_group_access dashboard_access_level;
BEGIN
    -- Check if collection is public
    SELECT is_public INTO v_is_public
    FROM dashboard_collections WHERE id = p_collection_id;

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
        SELECT 1 FROM dashboard_collections
        WHERE id = p_collection_id AND owner_id = p_user_id
    ) INTO v_is_owner;

    IF v_is_owner THEN
        RETURN TRUE;
    END IF;

    -- Check group access
    SELECT MAX(cga.access_level) INTO v_group_access
    FROM collection_group_access cga
    JOIN user_groups ug ON ug.group_id = cga.group_id
    WHERE cga.collection_id = p_collection_id AND ug.user_id = p_user_id;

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

-- Get all ancestors of a collection (for breadcrumb)
-- Includes depth limit of 50 levels to prevent infinite recursion
CREATE OR REPLACE FUNCTION get_collection_ancestors(p_collection_id UUID)
RETURNS TABLE(id UUID, name VARCHAR(255), depth INTEGER) AS $$
WITH RECURSIVE ancestors AS (
    SELECT c.id, c.name, c.parent_id, 0 as depth
    FROM dashboard_collections c
    WHERE c.id = p_collection_id

    UNION ALL

    SELECT c.id, c.name, c.parent_id, a.depth + 1
    FROM dashboard_collections c
    JOIN ancestors a ON c.id = a.parent_id
    WHERE a.depth < 50  -- Depth limit to prevent infinite recursion
)
SELECT ancestors.id, ancestors.name, ancestors.depth
FROM ancestors
WHERE ancestors.id != p_collection_id
ORDER BY depth DESC;
$$ LANGUAGE sql;

-- Get all descendants of a collection (for deletion/permission checks)
-- Includes depth limit of 50 levels to prevent infinite recursion
CREATE OR REPLACE FUNCTION get_collection_descendants(p_collection_id UUID)
RETURNS TABLE(id UUID, name VARCHAR(255), depth INTEGER) AS $$
WITH RECURSIVE descendants AS (
    SELECT c.id, c.name, c.parent_id, 0 as depth
    FROM dashboard_collections c
    WHERE c.id = p_collection_id

    UNION ALL

    SELECT c.id, c.name, c.parent_id, d.depth + 1
    FROM dashboard_collections c
    JOIN descendants d ON c.parent_id = d.id
    WHERE d.depth < 50  -- Depth limit to prevent infinite recursion
)
SELECT descendants.id, descendants.name, descendants.depth
FROM descendants
WHERE descendants.id != p_collection_id
ORDER BY depth ASC;
$$ LANGUAGE sql;

-- ============================================================================
-- TRIGGERS
-- ============================================================================

-- Update timestamp trigger
CREATE OR REPLACE FUNCTION update_collection_timestamp()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trigger_update_collection_timestamp ON dashboard_collections;
CREATE TRIGGER trigger_update_collection_timestamp
    BEFORE UPDATE ON dashboard_collections
    FOR EACH ROW
    EXECUTE FUNCTION update_collection_timestamp();

-- ============================================================================
-- FEATURE FLAG
-- ============================================================================

INSERT INTO feature_flags (flag_key, enabled, description)
VALUES ('analytics_collections', true, 'Enable dashboard collections/folders feature')
ON CONFLICT (flag_key) DO NOTHING;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE dashboard_collections IS 'Hierarchical folders for organizing dashboards';
COMMENT ON TABLE dashboard_collection_items IS 'Many-to-many relationship between collections and dashboards';
COMMENT ON TABLE collection_group_access IS 'Group-based access control for collections';
COMMENT ON FUNCTION has_collection_access IS 'Check if user has access to collection via GBAC';
COMMENT ON FUNCTION get_collection_ancestors IS 'Get all parent collections for breadcrumb navigation';
COMMENT ON FUNCTION get_collection_descendants IS 'Get all child collections recursively';
