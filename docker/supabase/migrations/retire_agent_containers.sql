-- Retire Langflow, n8n, opencode and the Claude Code workspace from the
-- Foundry container catalog (CAT-403, decision D7 of 2026-12-29: Kaiju is the
-- only place agents run).
--
-- Fresh installs no longer seed these rows (init/18-compute-schema.sql). A
-- database installed earlier may hold some of them; the live one held `n8n`
-- with one stopped Runtime. This marks whichever rows exist `disabled`, the
-- catalog's existing "cannot be provisioned" status, so they show as
-- unavailable and cannot be picked.
--
-- It deletes NOTHING: no catalog row, no Runtime, no volume, no build
-- history. compute_workspaces.runtime_id is ON DELETE RESTRICT, so a row with
-- a Runtime could not be deleted anyway. The existing stopped Runtime keeps
-- its row and its PVC until its owner confirms the deletion, which is then
-- done through the API (DELETE on the Runtime), not here. Once no Runtime
-- refers to a retired row an administrator can delete the row from the
-- Containers admin page.
--
-- The compute service also refuses to create or start a Runtime on these
-- slugs regardless of status (core/compute/retired.py), so the order of this
-- migration and the API rollout does not matter; apply it either side.
--
-- Idempotent; a no-op where none of the rows exist. Apply:
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 \
--     < docker/supabase/migrations/retire_agent_containers.sql
SET search_path TO compute, public;

UPDATE compute_runtimes
   SET status = 'disabled'
 WHERE slug IN ('langflow', 'n8n', 'claude-code',
                'opencode-tui', 'opencode-web', 'opencode-agent')
   AND status <> 'disabled';

-- Report what is left for the owner to decide on (read-only).
SELECT r.slug,
       r.status,
       count(w.id) FILTER (WHERE w.status <> 'terminated') AS runtimes_remaining
  FROM compute_runtimes r
  LEFT JOIN compute_workspaces w ON w.runtime_id = r.id
 WHERE r.slug IN ('langflow', 'n8n', 'claude-code',
                  'opencode-tui', 'opencode-web', 'opencode-agent')
 GROUP BY r.slug, r.status
 ORDER BY r.slug;
