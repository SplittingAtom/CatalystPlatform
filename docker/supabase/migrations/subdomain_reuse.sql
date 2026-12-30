-- The address of a deleted application can be used again (CAT-419).
--
-- A deleted application keeps its row until its volume is purged (48 hours by
-- default). The index counted that row, so the name stayed taken. It now leaves
-- `terminated` rows out; applications deleted before this give up theirs too.
--
-- Idempotent, a small table: applied by hand BEFORE the api image that carries
-- CAT-419 rolls to compute (the older image works with it as well):
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 -f - < subdomain_reuse.sql
SET search_path TO compute, public;

BEGIN;
DROP INDEX IF EXISTS uq_compute_workspaces_subdomain;
CREATE UNIQUE INDEX uq_compute_workspaces_subdomain
    ON compute_workspaces(subdomain) WHERE subdomain IS NOT NULL AND status <> 'terminated';
COMMIT;
