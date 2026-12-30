-- The Deployments page (CAT-400): where each deploy came from, and when a
-- private application was last opened.
--
-- Additive and idempotent; applied by hand BEFORE the api image that carries
-- CAT-400 rolls to compute (starting a deploy writes the new columns):
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 -f - < deployments_page.sql
-- The serving schema needs nothing here: the serving service adds its own
-- columns and tables when it starts.
SET search_path TO compute, public;

-- client, agent and conversation are what the caller said about itself
-- (core/compute/deploy_origin.py): shown as reported, never used to decide.
ALTER TABLE compute_app_deploys ADD COLUMN IF NOT EXISTS client       VARCHAR(100);
ALTER TABLE compute_app_deploys ADD COLUMN IF NOT EXISTS agent        VARCHAR(200);
ALTER TABLE compute_app_deploys ADD COLUMN IF NOT EXISTS conversation VARCHAR(200);
-- How the caller signed in, established by the platform:
-- session | api_key | app_key | mcp:<client id>
ALTER TABLE compute_app_deploys ADD COLUMN IF NOT EXISTS connection   VARCHAR(300);

CREATE TABLE IF NOT EXISTS compute_app_use (
    workspace_id   UUID PRIMARY KEY REFERENCES compute_workspaces(id) ON DELETE CASCADE,
    last_opened_at TIMESTAMPTZ,   -- by its owner, while private
    private_since  TIMESTAMPTZ    -- when it was last made private; NULL = not changed
);

-- From when on uses are recorded without a gap. Without it "never opened"
-- could not be told from "not recorded".
CREATE TABLE IF NOT EXISTS compute_use_tracking (
    source  VARCHAR(32) PRIMARY KEY,
    since   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
