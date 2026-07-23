#!/usr/bin/env bash
# Idempotently deploy Demo 1 (Auto-Profiler) — spec 027664d7.
# Order matters: ARM THE REACTION (with budgets + dead-man) FIRST, then start
# the generator, so the guardrails are live before any load.
#
#   DEMO1_API_KEY=<data-engineer SA key>  ./apply.sh
#
# Requires: kubectl context on the cluster (run on compute1), and the reaction
# API reachable in-cluster at ${REACTION_API:-https://foundry.atom.splittingatom.io/bff} with an admin bearer in
# ADMIN_JWT (mint via the demo account). Reads reaction.json + sensors-seed.ndjson
# from this dir. NEVER commits the SA key or JWT.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NS=catalyst
KUBECTL="${KUBECTL:-kubectl}"
: "${DEMO1_API_KEY:?set DEMO1_API_KEY to the demo1 Data-Engineer service-account key}"
: "${ADMIN_JWT:?set ADMIN_JWT to an admin bearer token}"

echo "== 1. seed ConfigMap =="
$KUBECTL create configmap demo1-sensors-seed -n "$NS" \
  --from-file=sensors-seed.ndjson="$HERE/sensors-seed.ndjson" \
  --dry-run=client -o yaml | $KUBECTL apply -f -

echo "== 2. generator key Secret =="
$KUBECTL create secret generic demo1-generator-key -n "$NS" \
  --from-literal=API_KEY="$DEMO1_API_KEY" \
  --dry-run=client -o yaml | $KUBECTL apply -f -

echo "== 3. Reaction (create if absent) + ARM (guardrails live before load) =="
EXIST=$(curl -s -H "Authorization: Bearer $ADMIN_JWT" ${REACTION_API:-https://foundry.atom.splittingatom.io/bff}/reactions \
  | python3 -c 'import sys,json;print(next((r["id"] for r in json.load(sys.stdin) if r["name"]=="Auto-Profiler-D1"),""))' || true)
if [ -z "$EXIST" ]; then
  EXIST=$(curl -s -X POST ${REACTION_API:-https://foundry.atom.splittingatom.io/bff}/reactions -H "Authorization: Bearer $ADMIN_JWT" \
    -H 'Content-Type: application/json' -d @"$HERE/reaction.json" \
    | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
  echo "   created reaction $EXIST"
else
  echo "   reaction exists: $EXIST"
fi
curl -s -X POST "${REACTION_API:-https://foundry.atom.splittingatom.io/bff}/reactions/$EXIST/arm" -H "Authorization: Bearer $ADMIN_JWT" \
  | python3 -c 'import sys,json;d=json.load(sys.stdin);print("   armed:",d["name"],d["status"])'

echo "== 4. generator CronJob (starts producing load) =="
$KUBECTL apply -f "$HERE/cronjob.yaml"

echo "== done — reaction armed + generator scheduled (*/10). Kick one now with: =="
echo "   $KUBECTL create job -n $NS --from=cronjob/demo1-sensors-generator demo1-manual-\$(date +%s)"
