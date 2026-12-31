#!/usr/bin/env bash
# Checks the network policies of the two databases (CAT-372). Run on compute1.
# Opens a new TCP connection from every running client pod (must work), from a running
# Foundry workspace and from an unlisted pod in `catalyst` (must be refused).
# Read-only, apart from one short-lived probe pod.
set -uo pipefail
K="${KUBECTL:-sudo kubectl}"
NS=catalyst
OUT=$(mktemp -d)
trap 'rm -rf "$OUT"; $K delete pod np-db-stranger -n $NS --wait=false >/dev/null 2>&1' EXIT

# <namespace> <pod> <host> -> OK / BLOCKED / NO-TOOL
try() {
  local out
  out=$($K exec -n "$1" "$2" -- python3 -c "
import socket
try: socket.create_connection(('$3', 5432), 4); print('OK')
except OSError: print('BLOCKED')" 2>/dev/null | tail -1)
  [ -n "$out" ] || out=$($K exec -n "$1" "$2" -- sh -c "
command -v nc >/dev/null || { echo NO-TOOL; exit; }
nc -z -w 4 $3 5432 && echo OK || echo BLOCKED" 2>/dev/null | tail -1)
  echo "${out:-NO-TOOL}"
}
check() { # <label> <want> <namespace> <pod> <host>
  local got verdict=PASS; got=$(try "$3" "$4" "$5")
  [ "$got" = "$2" ] || verdict=FAIL
  # No shell in the image: look for its connection in the database instead.
  [ "$got" = NO-TOOL ] && verdict=LOOK
  echo "$verdict  $5 <- $1: $got" > "$OUT/$5.$1.$4"
}
running() { $K get pods -n "$1" -l "$2" --field-selector=status.phase=Running -o jsonpath='{range .items[*]}{.metadata.name}{"\n"}{end}'; }

$K run np-db-stranger -n $NS --image=postgres:16-alpine --restart=Never --command -- sleep 60 >/dev/null
$K wait -n $NS --for=condition=ready pod/np-db-stranger --timeout=30s >/dev/null
sleep 5

for app in api compute duckdb-query scheduler-worker serving forgejo postgres-exporter-catalog; do
  for p in $(running $NS app.kubernetes.io/name=$app); do check $app OK $NS "$p" postgres & done
done
for app in api compute duckdb-query scheduler-worker serving models catalyst-models shield supabase-auth postgres-exporter-app; do
  for p in $(running $NS app.kubernetes.io/name=$app); do check $app OK $NS "$p" supabase-db & done
done
for p in $(running $NS app=workspaces-bff); do check workspaces-bff OK $NS "$p" supabase-db & done

ws=$($K get pods -A -l 'app.kubernetes.io/managed-by=catalyst-compute' --field-selector=status.phase=Running \
  -o jsonpath='{range .items[*]}{.metadata.namespace} {.metadata.name}{"\n"}{end}' | head -1)
[ -n "$ws" ] || ws=$($K get pods -A --field-selector=status.phase=Running --no-headers | awk '$1 ~ /^catalyst-ws-/ {print $1, $2; exit}')
for db in postgres supabase-db; do
  check unlisted-pod BLOCKED $NS np-db-stranger $db &
  # shellcheck disable=SC2086
  [ -n "$ws" ] && check workspace BLOCKED $ws $db.$NS.svc.cluster.local &
done
wait
sort "$OUT"/* | uniq -c
[ -n "$ws" ] || { echo "FAIL  no running workspace to test from"; exit 1; }
! grep -q '^FAIL' "$OUT"/*
