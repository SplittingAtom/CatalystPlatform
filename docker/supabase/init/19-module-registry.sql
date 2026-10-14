-- ============================================================================
-- Module Registry: Modules Become Data
-- ============================================================================
-- Replaces the hardcoded module_type ENUM as the source of truth for
-- protected modules. New Catalyst components register a row here instead of
-- requiring an ALTER TYPE + code release.
--
-- 1. Creates public.modules (the registry) and seeds the 10 current modules.
-- 2. Converts role_permissions / group_permissions / service_account_permissions
--    module columns from module_type ENUM to TEXT with an FK to the registry.
-- 3. Recreates the SQL helper functions with TEXT parameters.
--
-- The module_type ENUM itself is left in place (unused) so this script is
-- safe to run on existing databases.
--
-- Run after: 18-compute-schema.sql
-- See: docs/specs/user-service-foundations.md (Workstream A)
-- ============================================================================

-- ============================================================================
-- 1. MODULE REGISTRY TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS public.modules (
    key TEXT PRIMARY KEY
        CONSTRAINT module_key_format CHECK (key ~ '^[a-z][a-z0-9_]{1,63}$'),
    display_name TEXT NOT NULL,
    description TEXT,
    -- Actions this module supports; 'reader'/'contributor' access levels map
    -- onto these bundles (Workstream B).
    actions JSONB NOT NULL DEFAULT '["read", "write", "manage"]'::jsonb,
    -- Protected modules cannot be unregistered (core platform modules).
    is_protected BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

DROP TRIGGER IF EXISTS trigger_modules_updated_at ON public.modules;
CREATE TRIGGER trigger_modules_updated_at
    BEFORE UPDATE ON public.modules
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- 2. SEED THE CURRENT MODULES
-- ============================================================================

INSERT INTO public.modules (key, display_name, description, is_protected) VALUES
    ('catalog',         'Neutron',         'Iceberg catalog: namespaces, tables, schemas', TRUE),
    ('ingestion',       'Ingestion',       'Data ingestion pipelines and uploads',         TRUE),
    ('query',           'Query',           'SQL query execution against the lake',         TRUE),
    ('logs',            'Logs',            'Workload and platform logs',                   TRUE),
    ('scheduler',       'Scheduler',       'Scheduled jobs and triggers',                  TRUE),
    ('configurations',  'Configurations',  'Platform configuration management',            TRUE),
    ('user_management', 'User Management', 'Users, groups, roles, and API keys',           TRUE),
    ('shield',          'Data Policies',   'Row filters, masking, and data policies',      TRUE),
    ('workspaces',      'Workspaces',      'User workspaces and saved work',               TRUE),
    ('compute',         'Compute',         'Kubernetes workspace provisioning',            TRUE),
    ('agents',          'Agents',          'Agent coordination streams and event access',  TRUE)
ON CONFLICT (key) DO NOTHING;

-- ============================================================================
-- 3. CONVERT PERMISSION TABLES FROM module_type ENUM TO TEXT + FK
-- ============================================================================

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'role_permissions'
          AND column_name = 'module'
          AND udt_name = 'module_type'
    ) THEN
        ALTER TABLE role_permissions
            ALTER COLUMN module TYPE TEXT USING module::text;
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'group_permissions'
          AND column_name = 'module'
          AND udt_name = 'module_type'
    ) THEN
        ALTER TABLE group_permissions
            ALTER COLUMN module TYPE TEXT USING module::text;
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'service_account_permissions'
          AND column_name = 'module'
          AND udt_name = 'module_type'
    ) THEN
        ALTER TABLE service_account_permissions
            ALTER COLUMN module TYPE TEXT USING module::text;
    END IF;
END $$;

-- FK to the registry: permission rows for unregistered modules are invalid.
-- ON DELETE CASCADE cleans up grants when a module is unregistered.
-- Grants for modules that never registered (legacy seeds) are dropped first so
-- the constraints can be added on a fresh install as well as an existing DB.
DELETE FROM role_permissions WHERE module NOT IN (SELECT key FROM public.modules);
DELETE FROM group_permissions WHERE module NOT IN (SELECT key FROM public.modules);
DELETE FROM service_account_permissions WHERE module NOT IN (SELECT key FROM public.modules);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.table_constraints
        WHERE constraint_name = 'fk_role_permissions_module'
    ) THEN
        ALTER TABLE role_permissions
            ADD CONSTRAINT fk_role_permissions_module
            FOREIGN KEY (module) REFERENCES public.modules(key) ON DELETE CASCADE;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM information_schema.table_constraints
        WHERE constraint_name = 'fk_group_permissions_module'
    ) THEN
        ALTER TABLE group_permissions
            ADD CONSTRAINT fk_group_permissions_module
            FOREIGN KEY (module) REFERENCES public.modules(key) ON DELETE CASCADE;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM information_schema.table_constraints
        WHERE constraint_name = 'fk_service_account_permissions_module'
    ) THEN
        ALTER TABLE service_account_permissions
            ADD CONSTRAINT fk_service_account_permissions_module
            FOREIGN KEY (module) REFERENCES public.modules(key) ON DELETE CASCADE;
    END IF;
END $$;

-- ============================================================================
-- 4. RECREATE SQL HELPERS WITH TEXT PARAMETERS
-- ============================================================================
-- These are convenience functions for ad-hoc SQL; application permission
-- resolution happens in Python (core/permissions.py).

DROP FUNCTION IF EXISTS get_effective_permission(UUID, module_type);
DROP FUNCTION IF EXISTS has_access(UUID, module_type, access_level);

CREATE OR REPLACE FUNCTION get_effective_permission(p_user_id UUID, p_module TEXT)
RETURNS access_level AS $$
DECLARE
    v_is_super_admin BOOLEAN;
    v_user_role_access access_level;
    v_max_group_role_access access_level;
    v_max_group_override_access access_level;
    v_effective access_level;
BEGIN
    SELECT is_super_admin INTO v_is_super_admin FROM users WHERE id = p_user_id;
    IF v_is_super_admin THEN
        RETURN 'contributor'::access_level;
    END IF;

    -- 1. Direct user role permissions
    SELECT rp.access INTO v_user_role_access
    FROM users u
    JOIN role_permissions rp ON rp.role_id = u.role_id
    WHERE u.id = p_user_id AND rp.module = p_module;

    -- 2. Max permissions from group roles
    SELECT MAX(rp.access) INTO v_max_group_role_access
    FROM user_groups ug
    JOIN groups g ON g.id = ug.group_id
    JOIN role_permissions rp ON rp.role_id = g.role_id
    WHERE ug.user_id = p_user_id AND rp.module = p_module;

    -- 3. Max group-specific permission overrides
    SELECT MAX(gp.access) INTO v_max_group_override_access
    FROM user_groups ug
    JOIN group_permissions gp ON gp.group_id = ug.group_id
    WHERE ug.user_id = p_user_id AND gp.module = p_module;

    v_effective := GREATEST(
        COALESCE(v_user_role_access, 'none'::access_level),
        COALESCE(v_max_group_role_access, 'none'::access_level),
        COALESCE(v_max_group_override_access, 'none'::access_level)
    );

    RETURN v_effective;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION has_access(p_user_id UUID, p_module TEXT, p_required_access access_level)
RETURNS BOOLEAN AS $$
BEGIN
    RETURN get_effective_permission(p_user_id, p_module) >= p_required_access;
END;
$$ LANGUAGE plpgsql;
