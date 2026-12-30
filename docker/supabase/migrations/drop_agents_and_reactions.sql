-- ============================================================================
-- Delete the agent data and drop the agent and Reactions tables (CAT-401, part 2 of 2)
--
-- DESTRUCTIVE. There is no way back except the backup; the steps are at the end.
--
-- Run it only when ALL of this is true:
--   1. The image with CAT-401 is live on every deployment that uses the API image
--      (api, compute, scheduler-worker, duckdb-query). An older image reads the
--      columns dropped here, so it cannot list or start a Runtime afterwards.
--   2. Every agent Runtime was deleted, with the OLD image: the new one no longer
--      shows them, so it cannot delete them.
--   3. scripts/db/agents-inventory.sql reports no blocker, and
--      scripts/db/backup-agents.sh has written its file.
--
-- It deletes the rows of type 'agent' before anything else. It refuses, and
-- changes nothing, when it finds something it does not expect; the message lists
-- every reason. No CASCADE: an object that still depends on one of these tables
-- also stops it. One transaction; running it again does nothing.
--
-- When the agent rows are gone, the next pass of the compute reconciler deletes
-- the namespaces (and volumes) that belonged to them.
--
-- The value 'agent' of the type runtime_type stays: Postgres cannot drop it.
--
-- Apply:
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 \
--     < docker/supabase/migrations/drop_agents_and_reactions.sql
-- ============================================================================
BEGIN;
SET LOCAL search_path TO compute, public;
SET LOCAL lock_timeout TO '10s';

-- Nothing may change between the checks and the delete.
LOCK TABLE compute.compute_workspaces IN ACCESS EXCLUSIVE MODE;

DO $$
DECLARE
    problems TEXT[] := '{}';
    n BIGINT;
    c TEXT;
BEGIN
    SELECT count(*) INTO n FROM compute.compute_workspaces
     WHERE type::text = 'agent' AND status::text <> 'terminated';
    IF n > 0 THEN
        problems := problems || format('%s agent Runtime(s) are not terminated', n);
    END IF;

    SELECT count(*) INTO n FROM compute.compute_workspaces WHERE type::text = 'agent' AND locked;
    IF n > 0 THEN
        problems := problems || format('%s agent Runtime(s) are locked: somebody wants to keep the volume', n);
    END IF;

    -- These would disappear with the agent rows (ON DELETE CASCADE).
    FOREACH c IN ARRAY ARRAY['compute_app_deploys', 'compute_app_use'] LOOP
        IF to_regclass('compute.' || c) IS NOT NULL THEN
            EXECUTE format('SELECT count(*) FROM compute.%I x JOIN compute.compute_workspaces w '
                           'ON w.id = x.workspace_id WHERE w.type::text = ''agent''', c) INTO n;
            IF n > 0 THEN
                problems := problems || format('%s row(s) of %s belong to an agent Runtime', n, c);
            END IF;
        END IF;
    END LOOP;

    -- A foreign key added later could delete rows of a table nobody thought of.
    SELECT count(*), string_agg(conrelid::regclass::text, ', ') INTO n, c FROM pg_constraint
     WHERE contype = 'f' AND confrelid = 'compute.compute_workspaces'::regclass
       AND conrelid::regclass::text NOT IN (
           'compute_workspace_access', 'compute_audit_log', 'compute_app_deploys',
           'compute_app_use', 'agent_sessions');
    IF n > 0 THEN
        problems := problems || format('unknown table(s) reference compute_workspaces: %s', c);
    END IF;

    -- Columns that only an agent row may fill.
    FOREACH c IN ARRAY ARRAY['protocol_port', 'agent_state', 'agent_exit_code', 'agent_output',
                             'agent_timeout_seconds', 'agent_reaction_id', 'agent_correlation_id',
                             'agent_started_at', 'agent_finished_at', 'headless_service_account_id'] LOOP
        IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'compute'
                    AND table_name = 'compute_workspaces' AND column_name = c) THEN
            EXECUTE format('SELECT count(*) FROM compute.compute_workspaces '
                           'WHERE type::text <> ''agent'' AND %I IS NOT NULL', c) INTO n;
            IF n > 0 THEN
                problems := problems || format('%s Runtime(s) of another type have %s set', n, c);
            END IF;
        END IF;
    END LOOP;

    IF to_regclass('compute.agent_sessions') IS NOT NULL THEN
        EXECUTE 'SELECT count(*) FROM compute.agent_sessions s JOIN compute.compute_workspaces w '
                'ON w.id = s.runtime_id WHERE w.type::text <> ''agent''' INTO n;
        IF n > 0 THEN
            problems := problems || format('%s agent session(s) belong to a Runtime of another type', n);
        END IF;
    END IF;

    IF to_regclass('compute.reactions') IS NOT NULL THEN
        EXECUTE 'SELECT count(*) FROM compute.reactions WHERE status = ''armed''' INTO n;
        IF n > 0 THEN
            problems := problems || format('%s Reaction(s) are armed', n);
        END IF;
    END IF;

    -- Credentials that would stay valid with nobody left who knows about them.
    IF to_regclass('public.user_api_keys') IS NOT NULL THEN
        EXECUTE 'SELECT count(*) FROM public.user_api_keys k JOIN compute.compute_workspaces w '
                'ON w.lake_key_id = k.id WHERE w.type::text = ''agent'' AND k.is_active '
                'AND (k.expires_at IS NULL OR k.expires_at > now())' INTO n;
        IF n > 0 THEN
            problems := problems || format('%s lake key(s) of agent Runtimes still work: revoke them', n);
        END IF;
    END IF;
    IF to_regclass('compute.agent_service_accounts') IS NOT NULL THEN
        EXECUTE 'SELECT count(*) FROM compute.agent_service_accounts a JOIN public.service_accounts s '
                'ON s.id = a.service_account_id WHERE s.is_active IS NOT FALSE '
                'AND (s.expires_at IS NULL OR s.expires_at > now())' INTO n;
        IF n > 0 THEN
            problems := problems || format(
                '%s service account(s) of headless agents still work: delete them first', n);
        END IF;
    END IF;

    IF cardinality(problems) > 0 THEN
        RAISE EXCEPTION 'refused, nothing was changed: %', array_to_string(problems, '; ');
    END IF;
END $$;

-- 1. The rows, before anything that could make one unreadable. Their rows in
--    compute_workspace_access go with them; compute_audit_log keeps its rows.
DELETE FROM compute.compute_workspaces WHERE type::text = 'agent';

-- 2. Tables: the referencing ones first.
DROP TABLE IF EXISTS compute.approval_requests;
DROP TABLE IF EXISTS compute.agent_messages;
DROP TABLE IF EXISTS compute.agent_sessions;
DROP TABLE IF EXISTS compute.agent_user_settings;
DROP TABLE IF EXISTS compute.agent_workspace_defaults;
DROP TABLE IF EXISTS compute.agent_definitions;
DROP TABLE IF EXISTS compute.skills;
DROP TABLE IF EXISTS compute.mcp_oauth_states;
DROP TABLE IF EXISTS compute.mcp_oauth_clients;
DROP TABLE IF EXISTS compute.mcp_connections;
DROP TABLE IF EXISTS compute.mcp_registrations;
DROP TABLE IF EXISTS compute.tool_rules;
DROP TABLE IF EXISTS compute.memory_files;
DROP TABLE IF EXISTS compute.agent_service_accounts;
DROP TABLE IF EXISTS compute.agent_runs;
DROP TABLE IF EXISTS compute.reactions;
DROP FUNCTION IF EXISTS compute.set_reactions_updated_at();

-- 3. Indexes and columns of compute_workspaces. always_on and workspace_ref stay:
--    other Runtime types use them.
DROP INDEX IF EXISTS compute.uq_compute_workspaces_agent_pod;
DROP INDEX IF EXISTS compute.idx_compute_workspaces_agent_scope;
DROP INDEX IF EXISTS compute.idx_compute_workspaces_reaction;
DROP INDEX IF EXISTS compute.idx_compute_workspaces_agent_state;
ALTER TABLE compute.compute_workspaces
    DROP COLUMN IF EXISTS protocol_port,
    DROP COLUMN IF EXISTS idle_timeout_minutes,
    DROP COLUMN IF EXISTS token_quota_monthly,
    DROP COLUMN IF EXISTS agent_state,
    DROP COLUMN IF EXISTS agent_exit_code,
    DROP COLUMN IF EXISTS agent_output,
    DROP COLUMN IF EXISTS agent_timeout_seconds,
    DROP COLUMN IF EXISTS agent_reaction_id,
    DROP COLUMN IF EXISTS agent_correlation_id,
    DROP COLUMN IF EXISTS agent_started_at,
    DROP COLUMN IF EXISTS agent_finished_at,
    DROP COLUMN IF EXISTS agent_hibernate_on_completion,
    DROP COLUMN IF EXISTS headless_service_account_id;

COMMIT;

-- ============================================================================
-- Way back, needed before an image older than CAT-401 may run again (<commit> is
-- the last one without CAT-401). Agent rows are not put back: their volumes are gone.
--   1. The dropped tables, from the backup:
--        pg_restore -l <file> | grep -vE 'compute_workspace|TRIGGER compute reactions|agent_sessions_runtime_id_fkey' > toc
--        pg_restore -L toc -U supabase -d supabase --no-owner -1 <file>
--   2. The dropped columns: from docker/supabase/migrations of <commit>, run agent_type.sql,
--      agent_runtime_headless.sql, catalyst_agents_headless.sql and agent_runtime_workspace_ref.sql.
-- ============================================================================
