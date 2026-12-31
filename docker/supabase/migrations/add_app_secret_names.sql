-- ============================================================================
-- Existing Secrets an application reads by name (CAT-327)
-- ============================================================================
-- compute_workspaces.secret_names: names of Secrets in the application's own
-- namespace that are mounted as environment variables. Names only, never values.
--
-- Apply BEFORE rolling out ANY deployment on the api image (api, compute, serving,
-- scheduler-worker, duckdb-query): they select the column.
--   psql -U supabase -d supabase < docker/supabase/migrations/add_app_secret_names.sql
--
-- Idempotent and additive; the previous image ignores the column.
-- ============================================================================

ALTER TABLE compute.compute_workspaces
    ADD COLUMN IF NOT EXISTS secret_names TEXT[] NOT NULL DEFAULT '{}';
