-- Per-user stars for Foundry Projects and Workloads (spec e9523fa8 D15).
--
-- Deliberately NOT Forgejo native stars: Workloads have no Forgejo equivalent,
-- and one table answers "what did I star?" in a single query. Mirroring project
-- stars into Forgejo later is additive.
--
-- Stars are PRIVATE: no counts, no social surface, no way to learn that an
-- entity exists from someone else's row. Access loss is filtered at READ time
-- rather than deleted, because access can come back.
--
-- Idempotent; applied by hand:
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 -f - < foundry_favorites.sql
--
-- Lives in the `compute` schema (same as compute_workspaces) so the compute
-- service's app_db pool (search_path = compute, public) resolves it unqualified.
SET search_path TO compute, public;

CREATE TABLE IF NOT EXISTS compute.foundry_favorites (
    user_id      UUID        NOT NULL,
    -- 'project' | 'workload'
    entity_type  TEXT        NOT NULL CHECK (entity_type IN ('project', 'workload')),
    -- project: '{workspace}/{project}' · workload: the runtime UUID as text
    entity_id    TEXT        NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, entity_type, entity_id)
);

-- The home page reads "everything this user starred, newest first".
CREATE INDEX IF NOT EXISTS idx_foundry_favorites_user
    ON compute.foundry_favorites (user_id, created_at DESC);

-- The deletion paths read "every row pointing at this entity", across users.
CREATE INDEX IF NOT EXISTS idx_foundry_favorites_entity
    ON compute.foundry_favorites (entity_type, entity_id);
