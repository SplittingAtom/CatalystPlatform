-- Foundry Runtimes v1.4: Agent type schema (spec 1f94d8b3 D12/D14/D15/D16).
--
-- Idempotent; applied by hand against the live App DB (compute schema).
--   kubectl exec -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 -f - < agent_type.sql
--
-- Adds Agent-type fields to compute_workspaces + the agent_runs history table
-- (retained indefinitely, survives Runtime deletion; the PV is never the record).

SET search_path TO compute, public;

ALTER TABLE compute_workspaces
    ADD COLUMN IF NOT EXISTS protocol_port INTEGER,
    ADD COLUMN IF NOT EXISTS always_on BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS idle_timeout_minutes INTEGER NOT NULL DEFAULT 30,
    ADD COLUMN IF NOT EXISTS token_quota_monthly BIGINT;

-- Agent run history (D16). No FK to compute_workspaces — rows OUTLIVE the
-- Runtime (workspace_id kept as a plain UUID for lineage).
CREATE TABLE IF NOT EXISTS agent_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL,                  -- the agent Runtime (may be deleted)
    agent_slug VARCHAR(64) NOT NULL,
    caller_id UUID,                              -- who invoked
    kind VARCHAR(16) NOT NULL DEFAULT 'invoke',  -- invoke | chat
    status VARCHAR(16) NOT NULL DEFAULT 'running',  -- running|completed|failed|timeout|queued
    tokens_in BIGINT NOT NULL DEFAULT 0,
    tokens_out BIGINT NOT NULL DEFAULT 0,
    transcript_key VARCHAR(512),                 -- MinIO object key (30-day lifecycle)
    error TEXT,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ,
    duration_ms INTEGER
);
CREATE INDEX IF NOT EXISTS idx_agent_runs_workspace ON agent_runs(workspace_id);
CREATE INDEX IF NOT EXISTS idx_agent_runs_started ON agent_runs(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_runs_caller ON agent_runs(caller_id);
