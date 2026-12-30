-- Retire the catalyst-agent-pi container from the Foundry catalog (CAT-401, part 1 of 2).
--
-- Only headless runs, which Reactions started, used it. Its image source is
-- deleted and compute refuses the slug (core/compute/retired.py), so this only
-- makes the catalog say so, as retire_foundry_agent_container.sql does.
--
-- Deletes nothing and touches no Runtime. Idempotent; a no-op where the row does
-- not exist. Run it before or with the new image: the old image keeps working.
-- Part 2, drop_agents_and_reactions.sql, is destructive and comes later. Apply:
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 \
--     < docker/supabase/migrations/retire_agent_pi_container.sql
SET search_path TO compute, public;

UPDATE compute_runtimes
   SET status = 'disabled'
 WHERE slug = 'catalyst-agent-pi'
   AND status <> 'disabled';

-- Report what is left (read-only).
SELECT r.slug,
       r.status,
       count(w.id) FILTER (WHERE w.status <> 'terminated') AS runtimes_remaining
  FROM compute_runtimes r
  LEFT JOIN compute_workspaces w ON w.runtime_id = r.id
 WHERE r.slug = 'catalyst-agent-pi'
 GROUP BY r.slug, r.status;
