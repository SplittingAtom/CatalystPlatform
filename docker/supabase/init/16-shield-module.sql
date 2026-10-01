-- ============================================================================
-- Shield Module: Add 'shield' to GBAC Permission System
-- ============================================================================
-- Integrates Data Policies (Shield) into the standard GBAC permission model
-- so access can be granted via roles/groups instead of requiring super_admin.
--
-- Run after: 15-row-filter-migration.sql
-- ============================================================================

-- ============================================================================
-- 1. ADD 'shield' TO module_type ENUM
-- ============================================================================

ALTER TYPE module_type ADD VALUE IF NOT EXISTS 'shield';

-- ============================================================================
-- 2. CREATE OR UPDATE "Data Shepherd" ROLE
-- ============================================================================

-- Use a DO block to handle the case where the role may already exist with a
-- different UUID (e.g., created manually via the UI).
DO $$
DECLARE
    v_role_id UUID;
BEGIN
    -- Check if the role already exists by name
    SELECT id INTO v_role_id FROM roles WHERE name = 'Data Shepherd';

    IF v_role_id IS NULL THEN
        -- Create with the canonical seed UUID
        v_role_id := 'a0000001-0000-0000-0000-000000000005'::UUID;
        INSERT INTO roles (id, name, description, is_default)
        VALUES (v_role_id, 'Data Shepherd',
                'Manages data policies (Shield) with read access to catalog, query, and logs',
                FALSE);
    ELSE
        -- Update description on existing role
        UPDATE roles SET description = 'Manages data policies (Shield) with read access to catalog, query, and logs'
        WHERE id = v_role_id;
    END IF;

    -- Data Shepherd permissions (upsert). Only registered modules (19-module-registry.sql)
    -- are granted: legacy wrangling/bi/functions/gists rows would violate its FK on a fresh install.
    INSERT INTO role_permissions (role_id, module, access) VALUES
        (v_role_id, 'shield', 'contributor'),
        (v_role_id, 'catalog', 'reader'),
        (v_role_id, 'ingestion', 'none'),
        (v_role_id, 'query', 'reader'),
        (v_role_id, 'logs', 'reader'),
        (v_role_id, 'scheduler', 'none'),
        (v_role_id, 'configurations', 'none'),
        (v_role_id, 'user_management', 'none')
    ON CONFLICT DO NOTHING;

    -- Create "Data Shepherds" group mapped to this role
    INSERT INTO groups (id, name, description, role_id, created_at, updated_at)
    VALUES ('b0000001-0000-0000-0000-000000000020',
            'Data Shepherds',
            'Data governance team managing Shield data policies.',
            v_role_id,
            NOW(), NOW())
    ON CONFLICT (id) DO UPDATE SET
        role_id = EXCLUDED.role_id,
        description = EXCLUDED.description,
        updated_at = NOW();
END $$;

-- ============================================================================
-- 3. ADD shield:none TO EXISTING SEED ROLES
-- ============================================================================

INSERT INTO role_permissions (role_id, module, access) VALUES
    -- Data Engineer
    ('a0000001-0000-0000-0000-000000000001'::UUID, 'shield', 'none'),
    -- Business Analyst
    ('a0000001-0000-0000-0000-000000000002'::UUID, 'shield', 'none'),
    -- Data Scientist
    ('a0000001-0000-0000-0000-000000000003'::UUID, 'shield', 'none'),
    -- Viewer
    ('a0000001-0000-0000-0000-000000000004'::UUID, 'shield', 'none')
ON CONFLICT DO NOTHING;

-- ============================================================================
-- 4. UPDATE api_endpoint_policies CHECK CONSTRAINT
-- ============================================================================

-- Drop old constraint and add updated one that includes 'shield'
ALTER TABLE api_endpoint_policies DROP CONSTRAINT IF EXISTS valid_module;
ALTER TABLE api_endpoint_policies ADD CONSTRAINT valid_module CHECK (module IN (
    'catalog', 'ingestion', 'wrangling', 'query', 'bi',
    'logs', 'scheduler', 'configurations', 'user_management',
    'functions', 'gists', 'shield'
));

-- ============================================================================
-- 5. SEED ENDPOINT SECURITY POLICY FOR SHIELD
-- ============================================================================

INSERT INTO api_endpoint_policies (module, auth_mode, description) VALUES
    ('shield', 'key_auth', 'Data policy management (Shield)')
ON CONFLICT (module) DO NOTHING;
