-- Explicit Workspace scope of a Runtime without a Project (spec fc2ee8af,
-- ticket 751b402f). Mirrors the project_ref pattern. The two indexes for agent
-- pods it also created are gone (CAT-401).
-- Mirrored in docker/supabase/init/18-compute-schema.sql. Idempotent.
SET search_path TO compute, public;

ALTER TABLE compute_workspaces
    ADD COLUMN IF NOT EXISTS workspace_ref VARCHAR(63);
