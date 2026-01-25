-- ============================================================================
-- GBAC User Migration: Add users to role-matching groups
-- ============================================================================
-- This migration adds existing users to groups that have the same role
-- as their current direct role assignment. This preserves permissions
-- while transitioning to the GBAC model.
--
-- Run after: 05-gbac-seed-groups.sql (which creates the default groups)
--
-- SAFE TO RUN MULTIPLE TIMES: Uses INSERT ... ON CONFLICT DO NOTHING
-- ============================================================================

-- ============================================================================
-- PHASE 1: Add users to groups matching their current direct role
-- ============================================================================

-- Add users to groups where the group's role_id matches the user's role_id
-- Note: Using public.users to avoid conflict with auth.users in search_path
INSERT INTO public.user_groups (user_id, group_id, created_at)
SELECT
    u.id as user_id,
    g.id as group_id,
    NOW() as created_at
FROM public.users u
JOIN public.groups g ON g.role_id = u.role_id
WHERE u.role_id IS NOT NULL
  AND u.is_active = TRUE
  -- Skip if already a member
  AND NOT EXISTS (
      SELECT 1 FROM public.user_groups ug
      WHERE ug.user_id = u.id AND ug.group_id = g.id
  )
ON CONFLICT (user_id, group_id) DO NOTHING;

-- ============================================================================
-- PHASE 2: Add super admins to Platform Administrators group
-- ============================================================================

-- Add all super admins to the Platform Administrators group
INSERT INTO public.user_groups (user_id, group_id, created_at)
SELECT
    u.id as user_id,
    'b0000001-0000-0000-0000-000000000001'::uuid as group_id,
    NOW() as created_at
FROM public.users u
WHERE u.is_super_admin = TRUE
  AND u.is_active = TRUE
  -- Skip if already a member
  AND NOT EXISTS (
      SELECT 1 FROM public.user_groups ug
      WHERE ug.user_id = u.id AND ug.group_id = 'b0000001-0000-0000-0000-000000000001'::uuid
  )
ON CONFLICT (user_id, group_id) DO NOTHING;

-- ============================================================================
-- PHASE 3: Add users without a role to the Viewers group (default)
-- ============================================================================

-- Users with no role get added to the Viewers group
INSERT INTO public.user_groups (user_id, group_id, created_at)
SELECT
    u.id as user_id,
    'b0000001-0000-0000-0000-000000000005'::uuid as group_id,  -- Viewers group
    NOW() as created_at
FROM public.users u
WHERE u.role_id IS NULL
  AND u.is_super_admin = FALSE
  AND u.is_active = TRUE
  -- Skip if already in any group
  AND NOT EXISTS (
      SELECT 1 FROM public.user_groups ug WHERE ug.user_id = u.id
  )
ON CONFLICT (user_id, group_id) DO NOTHING;

-- ============================================================================
-- AUDIT LOG: Record the migration
-- ============================================================================

INSERT INTO auth_audit_log (event_type, details, created_at)
VALUES (
    'user_group_sync',
    jsonb_build_object(
        'migration', 'gbac-user-migration',
        'description', 'Migrated users to role-matching groups',
        'timestamp', NOW()::text
    ),
    NOW()
);

-- ============================================================================
-- SUMMARY: View migration results
-- ============================================================================

-- This SELECT shows the migration summary (run manually to verify)
-- SELECT
--     g.name as group_name,
--     r.name as role_name,
--     COUNT(ug.user_id) as member_count
-- FROM groups g
-- LEFT JOIN roles r ON r.id = g.role_id
-- LEFT JOIN user_groups ug ON ug.group_id = g.id
-- GROUP BY g.id, g.name, r.name
-- ORDER BY g.name;
