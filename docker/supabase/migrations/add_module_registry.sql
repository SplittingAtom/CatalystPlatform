-- ============================================================================
-- Module registry: modules become data (2026-07-08)
--
-- Mirrors docker/supabase/init/19-module-registry.sql for databases that
-- were initialized before the registry existed. Creates public.modules,
-- seeds the 10 protected platform modules, converts the module columns of
-- role_permissions / group_permissions / service_account_permissions from
-- the module_type ENUM to TEXT with an FK to the registry (ON DELETE
-- CASCADE), and recreates the get_effective_permission / has_access SQL
-- helpers with TEXT parameters. The module_type ENUM is left in place
-- (unused); PostgreSQL cannot drop enum values, and keeping the type also
-- lets the DROP FUNCTION statements below name it safely on re-runs.
--
-- Run against the app DB:
--   sudo kubectl exec -i supabase-db-0 -n catalyst -- \
--     psql -U supabase -d supabase < add_module_registry.sql
--
-- All statements are idempotent (IF NOT EXISTS / ON CONFLICT / guarded DO
-- blocks), so the migration is safe to re-run.
-- ============================================================================

BEGIN;

SET search_path TO public;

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

-- update_updated_at_column() is the shared trigger function created by
-- 01-catalyst-app-schema.sql; it exists on all deployed app databases.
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
    ('compute',         'Compute',         'Kubernetes workspace provisioning',            TRUE)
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
-- resolution happens in Python (core/permissions.py). The parameter type
-- changes from module_type to TEXT, so the old signatures must be dropped
-- first (CREATE OR REPLACE cannot change parameter types).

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

COMMIT;
