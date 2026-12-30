-- The always_on column of a Runtime (spec 1f94d8b3), set for model Runtimes.
-- The agent columns and the agent_runs table this file also created are gone
-- (CAT-401). Idempotent.
SET search_path TO compute, public;

ALTER TABLE compute_workspaces
    ADD COLUMN IF NOT EXISTS always_on BOOLEAN NOT NULL DEFAULT FALSE;
