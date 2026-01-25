-- ============================================================================
-- GBAC Migration: Group-Based Role Assignment
-- ============================================================================
-- This migration adds support for assigning roles to groups, enabling
-- users to inherit permissions through group membership.
--
-- Run after: 01-catalyst-app-schema.sql
-- ============================================================================

-- ============================================================================
-- SCHEMA CHANGES
-- ============================================================================

-- Add role_id to groups table (groups can now have an assigned role)
ALTER TABLE groups ADD COLUMN IF NOT EXISTS role_id UUID REFERENCES roles(id) ON DELETE SET NULL;

-- Add IdP metadata columns for future SCIM/OIDC integration
ALTER TABLE groups ADD COLUMN IF NOT EXISTS idp_id VARCHAR(255);
ALTER TABLE groups ADD COLUMN IF NOT EXISTS idp_source VARCHAR(100);
ALTER TABLE groups ADD COLUMN IF NOT EXISTS is_idp_managed BOOLEAN DEFAULT FALSE;

ALTER TABLE users ADD COLUMN IF NOT EXISTS idp_id VARCHAR(255);
ALTER TABLE users ADD COLUMN IF NOT EXISTS idp_source VARCHAR(100);

-- ============================================================================
-- INDEXES
-- ============================================================================

CREATE INDEX IF NOT EXISTS idx_groups_role_id ON groups(role_id);
CREATE INDEX IF NOT EXISTS idx_groups_idp_id ON groups(idp_id) WHERE idp_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_groups_idp_managed ON groups(is_idp_managed) WHERE is_idp_managed = TRUE;
CREATE INDEX IF NOT EXISTS idx_users_idp_id ON users(idp_id) WHERE idp_id IS NOT NULL;

-- ============================================================================
-- UPDATED PERMISSION RESOLUTION FUNCTION
-- ============================================================================

-- Drop and recreate the function to include group roles in permission calculation
CREATE OR REPLACE FUNCTION get_effective_permission(p_user_id UUID, p_module module_type)
RETURNS access_level AS $$
DECLARE
    v_is_super_admin BOOLEAN;
    v_user_role_access access_level;
    v_max_group_role_access access_level;
    v_max_group_override_access access_level;
    v_effective access_level;
BEGIN
    -- Check super admin status
    SELECT is_super_admin INTO v_is_super_admin
    FROM users WHERE id = p_user_id;

    IF v_is_super_admin THEN
        RETURN 'contributor'::access_level;
    END IF;

    -- 1. Get user's direct role permissions (deprecated, for backward compatibility)
    SELECT rp.access INTO v_user_role_access
    FROM users u
    JOIN role_permissions rp ON rp.role_id = u.role_id
    WHERE u.id = p_user_id AND rp.module = p_module;

    -- 2. Get max permissions from group roles (NEW - primary mechanism)
    SELECT MAX(rp.access) INTO v_max_group_role_access
    FROM user_groups ug
    JOIN groups g ON g.id = ug.group_id
    JOIN role_permissions rp ON rp.role_id = g.role_id
    WHERE ug.user_id = p_user_id AND rp.module = p_module;

    -- 3. Get max group-specific permission overrides
    SELECT MAX(gp.access) INTO v_max_group_override_access
    FROM user_groups ug
    JOIN group_permissions gp ON gp.group_id = ug.group_id
    WHERE ug.user_id = p_user_id AND gp.module = p_module;

    -- Effective = MAX of all three sources
    v_effective := GREATEST(
        COALESCE(v_user_role_access, 'none'::access_level),
        COALESCE(v_max_group_role_access, 'none'::access_level),
        COALESCE(v_max_group_override_access, 'none'::access_level)
    );

    RETURN v_effective;
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON COLUMN groups.role_id IS 'Optional role assigned to this group. Members inherit this role''s permissions.';
COMMENT ON COLUMN groups.idp_id IS 'External IdP identifier for this group (for SCIM sync)';
COMMENT ON COLUMN groups.idp_source IS 'Source IdP name (e.g., "azure_ad", "okta")';
COMMENT ON COLUMN groups.is_idp_managed IS 'If TRUE, membership is managed by IdP (read-only in Catalyst)';
COMMENT ON COLUMN users.idp_id IS 'External IdP identifier for this user (for SCIM sync)';
COMMENT ON COLUMN users.idp_source IS 'Source IdP name (e.g., "azure_ad", "okta")';
