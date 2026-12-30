-- What drop_agents_and_reactions.sql (CAT-401) would delete or drop. READ ONLY.
-- Shows counts, names and ids; no content and no credential. Works before and
-- after the migration (what is gone is left out).
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 < scripts/db/agents-inventory.sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL search_path TO compute, public;

\echo '== Tables to be dropped, with their rows'
SELECT c.relname AS table_name,
       (xpath('/row/n/text()', query_to_xml(
           format('SELECT count(*) AS n FROM compute.%I', c.relname), false, true, '')))[1]::text::bigint AS row_count
  FROM pg_class c
 WHERE c.relnamespace = 'compute'::regnamespace AND c.relkind = 'r'
   AND c.relname IN ('approval_requests', 'agent_messages', 'agent_sessions', 'agent_user_settings',
                     'agent_workspace_defaults', 'agent_definitions', 'skills', 'mcp_oauth_states',
                     'mcp_oauth_clients', 'mcp_connections', 'mcp_registrations', 'tool_rules',
                     'memory_files', 'agent_service_accounts', 'agent_runs', 'reactions')
 ORDER BY 1;

\echo '== Columns of compute_workspaces to be dropped: rows with a value other than the default'
SELECT a.attname AS column_name,
       (xpath('/row/n/text()', q.x))[1]::text::bigint AS agent_rows,
       (xpath('/row/o/text()', q.x))[1]::text::bigint AS other_rows
  FROM pg_attribute a
  LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
 CROSS JOIN LATERAL (SELECT query_to_xml(format(
           'SELECT count(*) FILTER (WHERE type::text = ''agent'') AS n, '
           'count(*) FILTER (WHERE type::text <> ''agent'') AS o '
           'FROM compute.compute_workspaces WHERE %I IS DISTINCT FROM %s',
           a.attname, coalesce(pg_get_expr(d.adbin, d.adrelid), 'NULL')), false, true, '') AS x) q
 WHERE a.attrelid = 'compute.compute_workspaces'::regclass AND NOT a.attisdropped
   AND a.attname IN ('protocol_port', 'idle_timeout_minutes', 'token_quota_monthly', 'agent_state',
                     'agent_exit_code', 'agent_output', 'agent_timeout_seconds', 'agent_reaction_id',
                     'agent_correlation_id', 'agent_started_at', 'agent_finished_at',
                     'agent_hibernate_on_completion', 'headless_service_account_id')
 ORDER BY a.attnum;

\echo '== Agent Runtimes: rows to be deleted. BLOCKER unless every one is terminated, not locked and has no deploy_rows or use_rows'
SELECT w.id, w.slug, r.slug AS container, w.status, w.locked, w.namespace, w.terminated_at,
       (SELECT count(*) FROM compute_workspace_access x WHERE x.workspace_id = w.id) AS access_rows,
       (SELECT count(*) FROM compute_app_deploys d WHERE d.workspace_id = w.id) AS deploy_rows,
       (SELECT count(*) FROM compute_app_use u WHERE u.workspace_id = w.id) AS use_rows
  FROM compute_workspaces w JOIN compute_runtimes r ON r.id = w.runtime_id
 WHERE w.type::text = 'agent'
 ORDER BY w.status, w.slug;

\echo '== Every foreign key to compute_workspaces (c: rows go with the agent row, n: set to NULL)'
SELECT conrelid::regclass AS table_name, confdeltype AS on_delete
  FROM pg_constraint
 WHERE contype = 'f' AND confrelid = 'compute.compute_workspaces'::regclass
 ORDER BY 1;

-- The tables below may be gone already.
SELECT to_regclass('compute.reactions') IS NOT NULL AS has_reactions,
       to_regclass('compute.agent_service_accounts') IS NOT NULL AS has_accounts,
       to_regclass('compute.mcp_connections') IS NOT NULL AS has_connections,
       to_regclass('public.user_api_keys') IS NOT NULL AS has_keys \gset

\if :has_reactions
\echo '== Reactions. BLOCKER if one is armed'
SELECT id, name, status, last_triggered_at FROM reactions ORDER BY name;
\endif

\if :has_accounts
\echo '== Service accounts of headless agents. BLOCKER while one still works'
SELECT a.workspace_ref, s.id, s.name, s.is_active, s.expires_at, s.last_used_at
  FROM agent_service_accounts a JOIN public.service_accounts s ON s.id = a.service_account_id
 ORDER BY 1;
\endif

\if :has_keys
\echo '== Lake keys of agent Runtimes that still work. BLOCKER if there is one'
SELECT w.slug, k.id AS key_id, k.expires_at
  FROM compute_workspaces w JOIN public.user_api_keys k ON k.id = w.lake_key_id
 WHERE w.type::text = 'agent' AND k.is_active AND (k.expires_at IS NULL OR k.expires_at > now());
\endif

\if :has_connections
\echo '== Stored sign-ins to outside MCP servers. Not a blocker: revoke them at the provider if wanted'
SELECT g.workspace_ref, g.name, c.status, c.expires_at
  FROM mcp_connections c JOIN mcp_registrations g ON g.id = c.registration_id
 ORDER BY 1, 2;
\endif

COMMIT;
