-- Retire the foundry-agent container from the Foundry catalog (CAT-388).
--
-- It was the reference image for conversational agents, which are gone. Its
-- image source is deleted and compute refuses the slug (core/compute/retired.py),
-- so this only makes the catalog say so: the row is marked `disabled`, as
-- retire_agent_containers.sql does for the containers CAT-403 retired.
--
-- `catalyst-agent-pi` is left alone on purpose: headless runs (Reactions) boot
-- it until CAT-401 removes them.
--
-- Deletes nothing and touches no Runtime. Idempotent; a no-op where the row
-- does not exist. Order against the API rollout does not matter. Apply:
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 \
--     < docker/supabase/migrations/retire_foundry_agent_container.sql
SET search_path TO compute, public;

UPDATE compute_runtimes
   SET status = 'disabled'
 WHERE slug = 'foundry-agent'
   AND status <> 'disabled';

-- Report what is left (read-only).
SELECT r.slug,
       r.status,
       count(w.id) FILTER (WHERE w.status <> 'terminated') AS runtimes_remaining
  FROM compute_runtimes r
  LEFT JOIN compute_workspaces w ON w.runtime_id = r.id
 WHERE r.slug = 'foundry-agent'
 GROUP BY r.slug, r.status;
