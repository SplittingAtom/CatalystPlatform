-- ============================================================================
-- Application lake keys limited to declared tables — CAT-384
-- ============================================================================
-- user_api_keys.table_scope: the tables an application key (ak_live_) may read.
--   NULL for every other key.
-- user_api_keys.deploy_project: the one project ("owner/repo") an AutoML Studio
--   key (also ak_live_) may deploy models in. NULL for every other key.
-- compute_workspaces.lake_tables: what the application declared in foundry.yaml.
--   NULL: still runs with its owner's key (created before CAT-384). '{}': declared nothing, holds no lake key.
--
-- Apply BEFORE rolling out ANY deployment on the api image (api, compute, serving,
-- scheduler-worker, duckdb-query): they select lake_tables and write the key columns.
--   psql -U supabase -d supabase < docker/supabase/migrations/add_app_lake_keys.sql
--
-- Idempotent and additive; the previous image ignores the columns.
-- ============================================================================

ALTER TABLE IF EXISTS public.user_api_keys
    ADD COLUMN IF NOT EXISTS table_scope TEXT[],
    ADD COLUMN IF NOT EXISTS deploy_project TEXT;
ALTER TABLE compute.compute_workspaces
    ADD COLUMN IF NOT EXISTS lake_tables TEXT[];
