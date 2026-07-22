-- Headless Agent Runtime (spec 0caa3c5e · Phase 1).
--
-- Lights up `type: agent` as an opencode HEADLESS run-to-completion substrate,
-- ADDITIVE to the v1.4 persistent-protocol agent (foundry-agent) — an agent
-- Runtime spawned WITH a prompt runs as a batch k8s Job (this migration's
-- columns); one spawned without keeps the v1.4 Deployment/Service behaviour.
--
-- Idempotent; applied by hand against the live App DB (compute schema):
--   kubectl exec -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 -f - < agent_runtime_headless.sql
SET search_path TO compute, public;

-- Per-run batch-agent state carried on the Runtime row. NULL agent_state ⇒ this
-- Runtime is not a batch agent (development / application / v1.4 protocol agent).
ALTER TABLE compute_workspaces
    ADD COLUMN IF NOT EXISTS agent_state VARCHAR(16),              -- pending|running|completed|failed|timeout
    ADD COLUMN IF NOT EXISTS agent_exit_code INTEGER,
    ADD COLUMN IF NOT EXISTS agent_output TEXT,                    -- captured final message (retrievable, P2 result loop)
    ADD COLUMN IF NOT EXISTS agent_timeout_seconds INTEGER,
    ADD COLUMN IF NOT EXISTS agent_reaction_id VARCHAR(128),       -- passthrough (null for manual Phase-1 spawns)
    ADD COLUMN IF NOT EXISTS agent_correlation_id VARCHAR(128),    -- passthrough (Phase 2 dispatcher populates)
    ADD COLUMN IF NOT EXISTS agent_started_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS agent_finished_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS agent_hibernate_on_completion BOOLEAN NOT NULL DEFAULT FALSE;

-- Aggregate agent usage by the spawning Reaction (Phase 2 budget / Phase 3 fleet).
CREATE INDEX IF NOT EXISTS idx_compute_workspaces_reaction
    ON compute_workspaces(agent_reaction_id) WHERE agent_reaction_id IS NOT NULL;
-- Cheap sweep for the reconciler: agents still in flight.
CREATE INDEX IF NOT EXISTS idx_compute_workspaces_agent_state
    ON compute_workspaces(agent_state) WHERE agent_state IN ('pending', 'running');

-- Register the headless opencode agent Container. ONE shared image
-- (workspace-opencode) already backs opencode-tui/-web; this row selects the
-- run-to-completion entrypoint via CATALYST_RUNTIME=opencode-agent and is the
-- only opencode Container that declares supported_types = {agent}.
INSERT INTO compute_runtimes (slug, name, description, image, app_port, source_type, status, supported_types)
VALUES
    ('opencode-agent', 'opencode (Agent · Headless)',
        'Headless opencode agent — runs an injected prompt to completion, then terminates (Reaction substrate)',
        'git.atom.splittingatom.io/catalyst-containers/workspace-opencode:latest',
        4096, 'builtin', 'ready', ARRAY['agent']::runtime_type[])
ON CONFLICT (slug) DO UPDATE
    SET supported_types = EXCLUDED.supported_types,
        name            = EXCLUDED.name,
        description      = EXCLUDED.description,
        image           = EXCLUDED.image,
        status          = EXCLUDED.status;
