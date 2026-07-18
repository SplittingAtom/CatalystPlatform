-- Compute extraction phase 1: move compute_* tables into their own schema,
-- owned by the catalyst-compute deployable (WS ticket a952d98f).
--
-- The compute service connects with APP_DB_SEARCH_PATH=compute,public so
-- unqualified table names resolve here first. Identity stays in public and
-- is referenced by ID only (owner display names resolve via public.users —
-- the residual join is explicit deprecation-window debt, see services notes).
--
-- Also retires the legacy Git-Repos compute config (NOT migrated, per the
-- extraction spec): workspace references nulled, FK/column/table dropped.
-- Run scripts/backup-git-repos first if an audit copy is wanted.

BEGIN;

CREATE SCHEMA IF NOT EXISTS compute;

-- ── Git-Repos retirement (before the move so FK cleanup is one-schema) ──
ALTER TABLE compute_workspaces DROP CONSTRAINT IF EXISTS compute_workspaces_git_repo_id_fkey;
ALTER TABLE compute_workspaces DROP COLUMN IF EXISTS git_repo_id;
ALTER TABLE compute_templates DROP CONSTRAINT IF EXISTS compute_templates_git_repo_id_fkey;
ALTER TABLE compute_templates DROP COLUMN IF EXISTS git_repo_id;
DROP TABLE IF EXISTS compute_git_repos;

-- ── Schema move ──
ALTER TABLE compute_runtimes        SET SCHEMA compute;
ALTER TABLE compute_packages        SET SCHEMA compute;
ALTER TABLE compute_templates       SET SCHEMA compute;
ALTER TABLE compute_workspaces      SET SCHEMA compute;
ALTER TABLE compute_workspace_access SET SCHEMA compute;
ALTER TABLE compute_builds          SET SCHEMA compute;
ALTER TABLE compute_audit_log       SET SCHEMA compute;

-- Runtime versions table exists on instances migrated with add_runtime_versions.sql
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.tables
               WHERE table_schema = 'public' AND table_name = 'compute_runtime_versions') THEN
        EXECUTE 'ALTER TABLE compute_runtime_versions SET SCHEMA compute';
    END IF;
END $$;

GRANT USAGE ON SCHEMA compute TO supabase;
GRANT ALL ON ALL TABLES IN SCHEMA compute TO supabase;

COMMIT;
