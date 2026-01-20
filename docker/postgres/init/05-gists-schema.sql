-- Gists Module Schema for Catalyst Data Platform
-- Cross-module service for saving and sharing code snippets
-- Supports private, group, and public visibility with multi-group sharing

-- ============================================================================
-- ENUMS
-- ============================================================================

-- Gist visibility levels
CREATE TYPE gist_visibility AS ENUM ('private', 'group', 'public');

-- Supported languages for syntax highlighting
CREATE TYPE gist_language AS ENUM (
    'sql',
    'python',
    'json',
    'yaml',
    'javascript',
    'typescript',
    'markdown',
    'text',
    'bash',
    'toml',
    'xml',
    'csv'
);

-- Change types for version history
CREATE TYPE gist_change_type AS ENUM ('create', 'update', 'restore');

-- ============================================================================
-- MAIN GISTS TABLE
-- ============================================================================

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

-- Trigger for updated_at
DROP TRIGGER IF EXISTS trigger_gists_updated_at ON gists;
CREATE TRIGGER trigger_gists_updated_at
    BEFORE UPDATE ON gists
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- Trigger for version increment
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

-- Indexes for gists
CREATE INDEX IF NOT EXISTS idx_gists_owner ON gists(owner_id);
CREATE INDEX IF NOT EXISTS idx_gists_visibility ON gists(visibility);
CREATE INDEX IF NOT EXISTS idx_gists_updated ON gists(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_gists_fork_of ON gists(fork_of);
CREATE INDEX IF NOT EXISTS idx_gists_language ON gists(language);

-- Full-text search index
CREATE INDEX IF NOT EXISTS idx_gists_search ON gists USING gin(
    to_tsvector('english', coalesce(title, '') || ' ' || coalesce(description, '') || ' ' || coalesce(content, ''))
);

-- ============================================================================
-- GIST GROUP ACCESS TABLE (Many-to-many for group visibility)
-- ============================================================================

CREATE TABLE IF NOT EXISTS gist_group_access (
    gist_id UUID NOT NULL REFERENCES gists(id) ON DELETE CASCADE,
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    granted_at TIMESTAMPTZ DEFAULT NOW(),
    granted_by UUID REFERENCES users(id) ON DELETE SET NULL,
    PRIMARY KEY (gist_id, group_id)
);

-- Indexes for group access lookups
CREATE INDEX IF NOT EXISTS idx_gist_group_access_gist ON gist_group_access(gist_id);
CREATE INDEX IF NOT EXISTS idx_gist_group_access_group ON gist_group_access(group_id);

-- ============================================================================
-- GIST VERSIONS TABLE (Version history)
-- ============================================================================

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

-- Index for version lookups
CREATE INDEX IF NOT EXISTS idx_gist_versions_gist ON gist_versions(gist_id, version DESC);

-- ============================================================================
-- GIST TAGS TABLE (Normalized tags)
-- ============================================================================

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

-- Index for tag lookups
CREATE INDEX IF NOT EXISTS idx_gist_tags_name ON gist_tags(name);
CREATE INDEX IF NOT EXISTS idx_gist_tags_usage ON gist_tags(usage_count DESC);

-- ============================================================================
-- GIST TAG ASSOCIATIONS TABLE (Many-to-many)
-- ============================================================================

CREATE TABLE IF NOT EXISTS gist_tag_associations (
    gist_id UUID NOT NULL REFERENCES gists(id) ON DELETE CASCADE,
    tag_id UUID NOT NULL REFERENCES gist_tags(id) ON DELETE CASCADE,
    PRIMARY KEY (gist_id, tag_id)
);

-- Indexes for tag associations
CREATE INDEX IF NOT EXISTS idx_gist_tag_associations_gist ON gist_tag_associations(gist_id);
CREATE INDEX IF NOT EXISTS idx_gist_tag_associations_tag ON gist_tag_associations(tag_id);

-- Trigger to update tag usage count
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

-- ============================================================================
-- GIST STARS TABLE (User favorites)
-- ============================================================================

CREATE TABLE IF NOT EXISTS gist_stars (
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    gist_id UUID NOT NULL REFERENCES gists(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (user_id, gist_id)
);

-- Index for star lookups
CREATE INDEX IF NOT EXISTS idx_gist_stars_user ON gist_stars(user_id);
CREATE INDEX IF NOT EXISTS idx_gist_stars_gist ON gist_stars(gist_id);

-- ============================================================================
-- HELPER FUNCTIONS
-- ============================================================================

-- Function to check if user can view a gist
CREATE OR REPLACE FUNCTION can_view_gist(p_user_id UUID, p_gist_id UUID)
RETURNS BOOLEAN AS $$
DECLARE
    v_visibility gist_visibility;
    v_owner_id UUID;
    v_has_group_access BOOLEAN;
BEGIN
    -- Get gist visibility and owner
    SELECT visibility, owner_id INTO v_visibility, v_owner_id
    FROM gists WHERE id = p_gist_id;

    IF NOT FOUND THEN
        RETURN FALSE;
    END IF;

    -- Owner can always view
    IF v_owner_id = p_user_id THEN
        RETURN TRUE;
    END IF;

    -- Check visibility
    CASE v_visibility
        WHEN 'public' THEN
            RETURN TRUE;
        WHEN 'group' THEN
            -- Check if user is member of any group with access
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

-- Function to get star count for a gist
CREATE OR REPLACE FUNCTION get_gist_star_count(p_gist_id UUID)
RETURNS INTEGER AS $$
BEGIN
    RETURN (SELECT COUNT(*) FROM gist_stars WHERE gist_id = p_gist_id);
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- FEATURE FLAG
-- ============================================================================

-- Insert gists_enabled feature flag
INSERT INTO feature_flags (flag_key, enabled, description, created_at)
VALUES (
    'gists_enabled',
    false,
    'Enable the Gists module for saving and sharing code snippets',
    NOW()
)
ON CONFLICT (flag_key) DO NOTHING;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE gists IS 'Main gists table storing code snippets with visibility control';
COMMENT ON TABLE gist_group_access IS 'Many-to-many mapping of gists to groups for group visibility';
COMMENT ON TABLE gist_versions IS 'Version history for gists with content snapshots';
COMMENT ON TABLE gist_tags IS 'Normalized tags for gist organization';
COMMENT ON TABLE gist_tag_associations IS 'Many-to-many mapping of gists to tags';
COMMENT ON TABLE gist_stars IS 'User favorites/stars for gists';

COMMENT ON TYPE gist_visibility IS 'Visibility levels: private (owner only), group (shared with groups), public (all users)';
COMMENT ON TYPE gist_language IS 'Supported programming languages for syntax highlighting';
COMMENT ON TYPE gist_change_type IS 'Types of changes tracked in version history';

COMMENT ON FUNCTION can_view_gist IS 'Check if a user has permission to view a gist based on visibility';
COMMENT ON FUNCTION get_gist_star_count IS 'Get the total number of stars for a gist';
