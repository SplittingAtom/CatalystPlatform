-- ============================================================================
-- Drop database objects for removed modules (2026-06-11)
--
-- The wrangling, insights/BI (incl. analytics share links and dashboard
-- collections), domain modeling, and functions modules were removed from the
-- codebase. This migration drops their tables, functions, types, feature
-- flags, and stale permission rows from the Supabase app database.
--
-- Run against the app DB:
--   sudo kubectl exec -i supabase-db-0 -n catalyst -- \
--     psql -U supabase -d supabase < drop_removed_modules.sql
--
-- All statements are idempotent (IF EXISTS / WHERE guards), so the migration
-- is safe to re-run.
-- ============================================================================

BEGIN;

-- ============================================================================
-- 1. Functions module
-- ============================================================================

DROP TABLE IF EXISTS function_executions CASCADE;
DROP TABLE IF EXISTS function_versions CASCADE;
DROP TABLE IF EXISTS function_group_access CASCADE;
DROP TABLE IF EXISTS functions CASCADE;

DROP FUNCTION IF EXISTS increment_function_version() CASCADE;
DROP FUNCTION IF EXISTS can_view_function(UUID, UUID) CASCADE;
DROP FUNCTION IF EXISTS can_invoke_function(UUID, UUID) CASCADE;

DROP TYPE IF EXISTS function_status CASCADE;
DROP TYPE IF EXISTS function_visibility CASCADE;
DROP TYPE IF EXISTS function_change_type CASCADE;

-- ============================================================================
-- 2. Insights/BI module + satellites (analytics, collections)
-- Children first; CASCADE handles any remaining dependent objects.
-- ============================================================================

-- Collections (dashboard folders)
DROP TABLE IF EXISTS collection_group_access CASCADE;
DROP TABLE IF EXISTS dashboard_collection_items CASCADE;
DROP TABLE IF EXISTS dashboard_collections CASCADE;

-- has_collection_access(UUID, UUID, dashboard_access_level) is dropped by
-- DROP TYPE dashboard_access_level CASCADE below (naming the enum in a DROP
-- FUNCTION signature would error on databases where the type never existed).
DROP FUNCTION IF EXISTS get_collection_ancestors(UUID) CASCADE;
DROP FUNCTION IF EXISTS get_collection_descendants(UUID) CASCADE;
DROP FUNCTION IF EXISTS update_collection_timestamp() CASCADE;

-- Analytics (share links, query cache, usage log, dashboard permissions)
DROP TABLE IF EXISTS analytics_usage_log CASCADE;
DROP TABLE IF EXISTS analytics_share_links CASCADE;
DROP TABLE IF EXISTS analytics_cache_entries CASCADE;
DROP TABLE IF EXISTS dashboard_group_access CASCADE;

-- has_dashboard_access(UUID, UUID, dashboard_access_level) is dropped by
-- DROP TYPE dashboard_access_level CASCADE below.
DROP FUNCTION IF EXISTS increment_share_view_count(VARCHAR) CASCADE;
DROP FUNCTION IF EXISTS increment_cache_hit_count(VARCHAR) CASCADE;

DROP TYPE IF EXISTS share_access_type CASCADE;
DROP TYPE IF EXISTS dashboard_access_level CASCADE;
DROP TYPE IF EXISTS analytics_event_type CASCADE;

-- BI core (dashboards, charts, templates)
DROP TABLE IF EXISTS bi_charts CASCADE;
DROP TABLE IF EXISTS bi_dashboard_versions CASCADE;
DROP TABLE IF EXISTS bi_templates CASCADE;
DROP TABLE IF EXISTS bi_dashboards CASCADE;

DROP FUNCTION IF EXISTS increment_dashboard_version() CASCADE;
DROP FUNCTION IF EXISTS increment_chart_version() CASCADE;
DROP FUNCTION IF EXISTS increment_template_usage(UUID) CASCADE;

-- ============================================================================
-- 3. Domain modeling module
-- ============================================================================

DROP TABLE IF EXISTS public.domain_group_access CASCADE;
DROP TABLE IF EXISTS public.domain_versions CASCADE;
DROP TABLE IF EXISTS public.domain_generated_views CASCADE;
DROP TABLE IF EXISTS public.entity_metrics CASCADE;
DROP TABLE IF EXISTS public.entity_fields CASCADE;
DROP TABLE IF EXISTS public.entity_table_relationships CASCADE;
DROP TABLE IF EXISTS public.entity_table_links CASCADE;
DROP TABLE IF EXISTS public.domain_entities CASCADE;
DROP TABLE IF EXISTS public.domains CASCADE;

-- NOTE: update_updated_at_column() is shared by many other tables — keep it.

-- ============================================================================
-- 4. Feature flags
-- ============================================================================

DELETE FROM feature_flags
WHERE flag_key IN (
    'functions_enabled',
    'domain_modeling_enabled',
    'analytics_collections',
    'bi_advanced_charts'
);

-- ============================================================================
-- 5. Stale permission rows ('wrangling' and 'bi' were removed from the
-- Module enum in code; the API now skips unknown modules, but clean up
-- anyway). Cast to text so this also runs cleanly on fresh databases whose
-- module_type enum no longer contains these values.
-- ============================================================================

DELETE FROM role_permissions            WHERE module::text IN ('wrangling', 'bi');
DELETE FROM group_permissions           WHERE module::text IN ('wrangling', 'bi');
DELETE FROM service_account_permissions WHERE module::text IN ('wrangling', 'bi');

-- Per-module endpoint auth policies (audit history in
-- api_endpoint_policy_audit is intentionally preserved).
DELETE FROM api_endpoint_policies WHERE module IN ('wrangling', 'bi', 'functions');

-- Seed group "Query Power Users" existed only to grant wrangling visibility.
DELETE FROM group_permissions WHERE group_id = 'b0000001-0000-0000-0000-000000000014';
DELETE FROM user_groups       WHERE group_id = 'b0000001-0000-0000-0000-000000000014';
DELETE FROM groups            WHERE id       = 'b0000001-0000-0000-0000-000000000014'
                                AND name     = 'Query Power Users';

-- ============================================================================
-- 6. Scheduler: 'pipeline' jobs executed wrangling pipelines and can no
-- longer run. Deleting a job cascades to its executions and dependencies.
-- ============================================================================

DELETE FROM scheduled_jobs WHERE job_type::text = 'pipeline';

-- Remove 'pipeline' from any reactor's advertised job types.
UPDATE reactors
SET capabilities = jsonb_set(
    capabilities,
    '{job_types}',
    (SELECT COALESCE(jsonb_agg(t), '[]'::jsonb)
     FROM jsonb_array_elements_text(capabilities->'job_types') AS t
     WHERE t <> 'pipeline')
)
WHERE capabilities->'job_types' ? 'pipeline';

-- ============================================================================
-- NOTE: PostgreSQL cannot drop individual enum values, so the now-unused
-- labels 'wrangling' and 'bi' in module_type and 'pipeline' in job_type
-- remain in existing databases. They are harmless: no rows reference them
-- and fresh installs create the enums without these values.
-- ============================================================================

COMMIT;
