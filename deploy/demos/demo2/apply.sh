#!/usr/bin/env bash
# Idempotently deploy Demo 2 (PII Sentinel) — spec 027664d7.
# ARM the Reaction (with guardrails) FIRST, then start the generator.
#
#   DEMO2_API_KEY=<SA key with catalog+ingestion+shield contributor>  \
#   ADMIN_JWT=<admin bearer>  REACTION_API=https://foundry.atom.splittingatom.io/bff \
#   KUBECTL="sudo kubectl"  ./apply.sh
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NS=catalyst
KUBECTL="${KUBECTL:-kubectl}"
REACTION_API="${REACTION_API:-https://foundry.atom.splittingatom.io/bff}"
: "${DEMO2_API_KEY:?set DEMO2_API_KEY (demo2-pii-sentinel SA key)}"
: "${ADMIN_JWT:?set ADMIN_JWT to an admin bearer token}"

echo "== 1. generator key Secret =="
$KUBECTL create secret generic demo2-generator-key -n "$NS" \
  --from-literal=API_KEY="$DEMO2_API_KEY" --dry-run=client -o yaml | $KUBECTL apply -f -

echo "== 2. Reaction (create if absent) + ARM =="
EXIST=$(curl -s -H "Authorization: Bearer $ADMIN_JWT" "$REACTION_API/reactions" \
  | python3 -c 'import sys,json;print(next((r["id"] for r in json.load(sys.stdin) if r["name"]=="PII-Sentinel-D2"),""))' || true)
if [ -z "$EXIST" ]; then
  EXIST=$(curl -s -X POST "$REACTION_API/reactions" -H "Authorization: Bearer $ADMIN_JWT" \
    -H 'Content-Type: application/json' -d @"$HERE/reaction.json" \
    | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
  echo "   created reaction $EXIST"
else
  echo "   reaction exists: $EXIST"
fi
curl -s -X POST "$REACTION_API/reactions/$EXIST/arm" -H "Authorization: Bearer $ADMIN_JWT" \
  | python3 -c 'import sys,json;d=json.load(sys.stdin);print("   armed:",d["name"],d["status"])'

echo "== 3. generator CronJob =="
$KUBECTL apply -f "$HERE/cronjob.yaml"
echo "== done — PII-Sentinel-D2 armed + generator scheduled (*/10). =="
