#!/usr/bin/env bash
# Creates the logins of the catalog database (CAT-373) and stores their passwords in the
# Secret catalyst-secrets. Run on compute1, with catalog-roles.sql next to it. Safe to run
# again: it keeps the passwords the Secret has. Prints no password. No service restarts.
set -euo pipefail
K="${KUBECTL:-sudo kubectl}"
NS="${NAMESPACE:-catalyst}"
SQL="$(dirname "$0")/catalog-roles.sql"

stored() { $K get secret catalyst-secrets -n "$NS" -o "jsonpath={.data.$1}" | base64 -d; }
ensure() { # <key>
  [ -z "$(stored "$1")" ] || return 0
  local new; new=$(openssl rand -base64 64 | tr -dc 'A-Za-z0-9' | cut -c1-32)  # it goes in a URL
  [ "${#new}" = 32 ]
  printf '{"data":{"%s":"%s"}}' "$1" "$(printf %s "$new" | base64 -w0)" |
    $K patch secret catalyst-secrets -n "$NS" --type merge --patch-file /dev/stdin
}
ensure CATALOG_APP_PASSWORD
ensure CATALOG_MONITOR_PASSWORD

{ printf "\\\\set app_password '%s'\n\\\\set monitor_password '%s'\n" \
    "$(stored CATALOG_APP_PASSWORD)" "$(stored CATALOG_MONITOR_PASSWORD)"
  cat "$SQL"; } |
  $K exec -i postgres-0 -n "$NS" -- psql -X -q -v ON_ERROR_STOP=1 -U catalyst -d iceberg_catalog
echo "logins ready"
