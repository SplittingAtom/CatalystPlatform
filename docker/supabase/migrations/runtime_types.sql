-- Foundry Runtimes: type system (spec 1f94d8b3 D1/D2).
--
-- Idempotent migration applied by hand against the live App DB (compute
-- schema), mirroring the columns added to 18-compute-schema.sql for fresh
-- installs. Safe to re-run.
--
--   kubectl exec -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 -f - < runtime_types.sql
--
-- Adds:
--   * runtime_type enum (development|application|agent)
--   * compute_runtimes.supported_types  (backfilled -> {development})
--   * compute_workspaces.type           (backfilled -> development, immutable)

SET search_path TO compute, public;

DO $$ BEGIN
    CREATE TYPE runtime_type AS ENUM ('development', 'application', 'agent');
EXCEPTION WHEN duplicate_object THEN null; END $$;

-- Container definitions declare which types they support. ADD COLUMN ... DEFAULT
-- backfills every existing row to {development} in one shot.
ALTER TABLE compute_runtimes
    ADD COLUMN IF NOT EXISTS supported_types runtime_type[]
    NOT NULL DEFAULT ARRAY['development']::runtime_type[];

-- Immutable per-instance type. Existing Runtimes are development.
ALTER TABLE compute_workspaces
    ADD COLUMN IF NOT EXISTS type runtime_type NOT NULL DEFAULT 'development';

-- Defensive backfill in case the column pre-existed as nullable.
UPDATE compute_workspaces SET type = 'development' WHERE type IS NULL;
UPDATE compute_runtimes
    SET supported_types = ARRAY['development']::runtime_type[]
    WHERE supported_types IS NULL OR cardinality(supported_types) = 0;
