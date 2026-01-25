-- ============================================================================
-- GBAC Seed Data: Default Groups with Role Assignments
-- ============================================================================
-- Creates default groups that map to the existing seed roles.
-- Each group is assigned a role, so members automatically inherit permissions.
--
-- Run after: 04-gbac-migration.sql
-- ============================================================================

-- ============================================================================
-- CORE ROLE-BASED GROUPS
-- ============================================================================

-- These groups directly map to the existing seed roles and serve as the
-- primary permission assignment mechanism.

INSERT INTO groups (id, name, description, role_id, created_at, updated_at) VALUES

-- Platform Administrators (super_admin flag, no role needed)
('b0000001-0000-0000-0000-000000000001',
 'Platform Administrators',
 'Full platform access including user management. Members should have is_super_admin=true.',
 NULL,
 NOW(), NOW()),

-- Data Engineers -> Data Engineer role
('b0000001-0000-0000-0000-000000000002',
 'Data Engineers',
 'Build and maintain data pipelines, manage catalog and ingestion.',
 'a0000001-0000-0000-0000-000000000001',
 NOW(), NOW()),

-- Business Analysts -> Business Analyst role
('b0000001-0000-0000-0000-000000000003',
 'Business Analysts',
 'Create dashboards, run queries, and explore data.',
 'a0000001-0000-0000-0000-000000000002',
 NOW(), NOW()),

-- Data Scientists -> Data Scientist role
('b0000001-0000-0000-0000-000000000004',
 'Data Scientists',
 'Data exploration, transformation, and analysis.',
 'a0000001-0000-0000-0000-000000000003',
 NOW(), NOW()),

-- Viewers -> Viewer role (default group for new users)
('b0000001-0000-0000-0000-000000000005',
 'Viewers',
 'Read-only access to catalog, queries, and dashboards. Default group for new users.',
 'a0000001-0000-0000-0000-000000000004',
 NOW(), NOW())

ON CONFLICT (id) DO UPDATE SET
  role_id = EXCLUDED.role_id,
  description = EXCLUDED.description,
  updated_at = NOW();

-- ============================================================================
-- EXTENDED SPECIALIZED GROUPS
-- ============================================================================

-- These groups provide specialized access patterns for common enterprise
-- scenarios. They use a base role (Viewer) plus permission overrides.

INSERT INTO groups (id, name, description, role_id, created_at, updated_at) VALUES

-- Scheduler Operators: Viewer + scheduler:contributor
('b0000001-0000-0000-0000-000000000010',
 'Scheduler Operators',
 'Operations team managing scheduled jobs. Viewer access plus scheduler management.',
 'a0000001-0000-0000-0000-000000000004',
 NOW(), NOW()),

-- Log Auditors: Viewer + logs:reader
('b0000001-0000-0000-0000-000000000011',
 'Log Auditors',
 'Compliance and audit team with log access. Viewer access plus log viewing.',
 'a0000001-0000-0000-0000-000000000004',
 NOW(), NOW()),

-- Config Managers: Viewer + configurations:contributor
('b0000001-0000-0000-0000-000000000012',
 'Config Managers',
 'Platform configuration management team. Viewer access plus configuration management.',
 'a0000001-0000-0000-0000-000000000004',
 NOW(), NOW()),

-- Ingestion Operators: Viewer + ingestion:contributor + catalog:reader
('b0000001-0000-0000-0000-000000000013',
 'Ingestion Operators',
 'Data loading team for batch ingestion operations. Viewer access plus ingestion capabilities.',
 'a0000001-0000-0000-0000-000000000004',
 NOW(), NOW()),

-- Query Power Users: Business Analyst + wrangling:reader
('b0000001-0000-0000-0000-000000000014',
 'Query Power Users',
 'Analysts who need additional wrangling visibility. Business Analyst access plus wrangling viewing.',
 'a0000001-0000-0000-0000-000000000002',
 NOW(), NOW())

ON CONFLICT (id) DO UPDATE SET
  role_id = EXCLUDED.role_id,
  description = EXCLUDED.description,
  updated_at = NOW();

-- ============================================================================
-- PERMISSION OVERRIDES FOR EXTENDED GROUPS
-- ============================================================================

-- These overrides add permissions beyond what the base role provides.

-- Scheduler Operators: +scheduler:contributor
INSERT INTO group_permissions (group_id, module, access, created_at, updated_at)
VALUES ('b0000001-0000-0000-0000-000000000010', 'scheduler', 'contributor', NOW(), NOW())
ON CONFLICT (group_id, module) DO UPDATE SET access = EXCLUDED.access, updated_at = NOW();

-- Log Auditors: +logs:reader
INSERT INTO group_permissions (group_id, module, access, created_at, updated_at)
VALUES ('b0000001-0000-0000-0000-000000000011', 'logs', 'reader', NOW(), NOW())
ON CONFLICT (group_id, module) DO UPDATE SET access = EXCLUDED.access, updated_at = NOW();

-- Config Managers: +configurations:contributor
INSERT INTO group_permissions (group_id, module, access, created_at, updated_at)
VALUES ('b0000001-0000-0000-0000-000000000012', 'configurations', 'contributor', NOW(), NOW())
ON CONFLICT (group_id, module) DO UPDATE SET access = EXCLUDED.access, updated_at = NOW();

-- Ingestion Operators: +ingestion:contributor
INSERT INTO group_permissions (group_id, module, access, created_at, updated_at)
VALUES ('b0000001-0000-0000-0000-000000000013', 'ingestion', 'contributor', NOW(), NOW())
ON CONFLICT (group_id, module) DO UPDATE SET access = EXCLUDED.access, updated_at = NOW();

-- Query Power Users: +wrangling:reader
INSERT INTO group_permissions (group_id, module, access, created_at, updated_at)
VALUES ('b0000001-0000-0000-0000-000000000014', 'wrangling', 'reader', NOW(), NOW())
ON CONFLICT (group_id, module) DO UPDATE SET access = EXCLUDED.access, updated_at = NOW();

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE groups IS 'User groups for team-based permissions. Groups can have an assigned role and/or custom permission overrides.';
