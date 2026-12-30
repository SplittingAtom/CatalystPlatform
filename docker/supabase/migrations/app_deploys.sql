-- Application deploys that run in the background (CAT-390).
--
-- POST /runtimes/{id}/deploy and /rollback now answer at once with a deploy
-- id; the git fetch, dependency install, checkout and restart run after the
-- response. This table holds one row per attempt so any compute replica can
-- answer GET /runtimes/{id}/deploys/{deploy_id}. The last-5 history of what
-- was actually deployed stays in compute_workspaces.annotations->'deploys'.
--
-- Additive and idempotent; applied by hand BEFORE the api image that carries
-- CAT-390 rolls (api, compute, scheduler-worker, serving and duckdb-query
-- share that image; only api and compute read this table):
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 -f - < app_deploys.sql
SET search_path TO compute, public;

CREATE TABLE IF NOT EXISTS compute_app_deploys (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id  UUID NOT NULL REFERENCES compute_workspaces(id) ON DELETE CASCADE,
    kind          VARCHAR(16) NOT NULL DEFAULT 'deploy',   -- deploy|rollback
    ref           TEXT NOT NULL,
    status        VARCHAR(16) NOT NULL DEFAULT 'queued',   -- queued|running|succeeded|failed
    step          VARCHAR(16) NOT NULL DEFAULT 'queued',   -- queued|fetch|install|checkout|restart|start|done
    commit_sha    TEXT,                                    -- set once the checkout succeeded
    previous_sha  TEXT,                                    -- what was running when the deploy began
    reason        TEXT,                                    -- why it failed, in plain words
    log_tail      TEXT,                                    -- last lines of the failed step's output
    requested_by  UUID,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),      -- heartbeat while queued|running
    finished_at   TIMESTAMPTZ
);

-- One deploy at a time per application.
CREATE UNIQUE INDEX IF NOT EXISTS uq_compute_app_deploys_active
    ON compute_app_deploys(workspace_id) WHERE status IN ('queued', 'running');
CREATE INDEX IF NOT EXISTS idx_compute_app_deploys_workspace
    ON compute_app_deploys(workspace_id, created_at DESC);

COMMENT ON TABLE compute_app_deploys IS
    'One row per Application Runtime deploy or rollback attempt: status, current step, failure reason and log tail (CAT-390).';
