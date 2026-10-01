-- Catalyst Agents (spec fc2ee8af, ticket 751b402f): explicit Workspace scope
-- for Project-less per-(user, workspace) Agent pods (D2). Mirrors the
-- project_ref pattern; NULL for every other Runtime.
-- Mirrored in docker/supabase/init/18-compute-schema.sql. Idempotent.
SET search_path TO compute, public;

ALTER TABLE compute_workspaces
    ADD COLUMN IF NOT EXISTS workspace_ref VARCHAR(63);

-- One live pod per (owner, name) for Project-less agent pods: concurrent
-- /agents/ensure calls cannot create duplicates (the loser re-reads).
CREATE UNIQUE INDEX IF NOT EXISTS uq_compute_workspaces_agent_pod
    ON compute_workspaces(owner_id, name)
    WHERE type = 'agent' AND workspace_ref IS NOT NULL AND status <> 'terminated';

CREATE INDEX IF NOT EXISTS idx_compute_workspaces_agent_scope
    ON compute_workspaces(owner_id, workspace_ref)
    WHERE type = 'agent' AND workspace_ref IS NOT NULL;
