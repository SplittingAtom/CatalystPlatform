#!/usr/bin/env bash
# Back up what drop_agents_and_reactions.sql (CAT-401) deletes or drops:
# the 16 tables, and compute_workspaces with the table whose rows go with it.
#
#   scripts/db/backup-agents.sh <new-file>
#
# Runs pg_dump in the database pod, so run it where kubectl works; it changes
# nothing there. Set PG_EXEC to reach the database another way. The file holds
# conversations and encrypted credentials: keep it private and out of git.
set -euo pipefail
out=${1:?usage: backup-agents.sh <new-file>}
[ ! -e "$out" ] || { echo "$out exists; choose another name" >&2; exit 1; }
PG_EXEC=${PG_EXEC:-sudo kubectl exec -n catalyst supabase-db-0 --}

args=()
for t in approval_requests agent_messages agent_sessions agent_user_settings \
         agent_workspace_defaults agent_definitions skills mcp_oauth_states \
         mcp_oauth_clients mcp_connections mcp_registrations tool_rules \
         memory_files agent_service_accounts agent_runs reactions \
         compute_workspaces compute_workspace_access; do
  args+=(-t "compute.$t")
done

umask 077
# --strict-names: fail if a table is missing instead of leaving it out.
# shellcheck disable=SC2086
if ! $PG_EXEC pg_dump -U supabase -d "${PGDATABASE:-supabase}" -Fc --strict-names "${args[@]}" > "$out.part"; then
  rm -f "$out.part"; echo "backup failed" >&2; exit 1
fi
mv "$out.part" "$out"
echo "wrote $out ($(wc -c < "$out") bytes)"
sha256sum "$out"
