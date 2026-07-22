-- Reactions (spec 0caa3c5e Phase 2): the event→agent wire.
--
-- A Reaction is durable config (survives dispatcher restarts — AC). match /
-- dispatch / guardrails are stored as JSONB (validated by Pydantic at the API
-- boundary). Distinct from the legacy `reactors` workload table.
--
-- Idempotent; applied by hand:
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 -f - < reactions.sql
--
-- Lives in the `compute` schema (same as compute_workspaces) so the compute
-- service's app_db pool (search_path = compute, public) resolves it unqualified.
SET search_path TO compute, public;

-- Drop a mistakenly-created copy in another schema (idempotent cleanup).
DROP TABLE IF EXISTS auth.reactions;

CREATE TABLE IF NOT EXISTS compute.reactions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            VARCHAR(200) NOT NULL,
    description     TEXT,
    -- 'draft' | 'armed' | 'disarmed' | 'tripped'
    status          VARCHAR(16) NOT NULL DEFAULT 'draft',
    disarmed_reason TEXT,
    match           JSONB NOT NULL,
    dispatch        JSONB NOT NULL,
    guardrails      JSONB NOT NULL DEFAULT '{}'::jsonb,
    spawn_count     BIGINT NOT NULL DEFAULT 0,
    last_triggered_at TIMESTAMPTZ,
    owner_id        UUID NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_reactions_status ON reactions(status);
CREATE INDEX IF NOT EXISTS idx_reactions_owner  ON reactions(owner_id);

-- updated_at trigger (reuse the shared function if present; define locally otherwise).
CREATE OR REPLACE FUNCTION set_reactions_updated_at() RETURNS trigger AS $$
BEGIN NEW.updated_at = NOW(); RETURN NEW; END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trigger_reactions_updated_at ON reactions;
CREATE TRIGGER trigger_reactions_updated_at
    BEFORE UPDATE ON reactions
    FOR EACH ROW EXECUTE FUNCTION set_reactions_updated_at();
