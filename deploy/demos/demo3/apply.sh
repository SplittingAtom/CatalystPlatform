#!/usr/bin/env bash
# Idempotently deploy Demo 3 (Event-Driven Cascade) — spec 027664d7.
#
# A 3-hop, completion-driven cascade under ONE correlation_id:
#   ingestion.completed(demo.orders_raw.batch_*)
#     -> R1 Stage-A Profiler   (agent profiles batch, writes audit row A)
#        -> R1.agent.result (data.reaction_id=R1)
#     -> R2 Stage-B CostWatchdog (data_equals reaction_id=R1; reads A, writes B)
#        -> R2.agent.result (data.reaction_id=R2)
#     -> R3 Stage-C Steward      (data_equals reaction_id=R2; reads A+B, writes C)
#        -> R3.agent.result (data.reaction_id=R3) -> matches NOBODY -> terminates.
#
# The id of each stage is captured at create time and injected into the next
# stage's match.data_equals.reaction_id (the __UPSTREAM__ placeholder), so the
# chain is a deterministic linear DAG (no fan-out, no loop) and is immune to the
# concurrently-running Demo 1/Demo 2 agent results on the shared agents:results.
#
#   DEMO3_API_KEY=<SA key: catalog+ingestion contributor on 'demo'>  \
#   ADMIN_JWT=<admin bearer>  REACTION_API=https://foundry.atom.splittingatom.io/bff \
#   API=https://catalyst-api.atom.splittingatom.io  KUBECTL="sudo kubectl"  ./apply.sh
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NS=catalyst
KUBECTL="${KUBECTL:-kubectl}"
REACTION_API="${REACTION_API:-https://foundry.atom.splittingatom.io/bff}"
API="${API:-https://catalyst-api.atom.splittingatom.io}"
: "${DEMO3_API_KEY:?set DEMO3_API_KEY (SA key with catalog+ingestion contributor on demo)}"
: "${ADMIN_JWT:?set ADMIN_JWT to an admin bearer token}"

jqid() { python3 -c 'import sys,json;print(json.load(sys.stdin).get("id",""))'; }
findid() { python3 -c "import sys,json;print(next((r['id'] for r in json.load(sys.stdin) if r['name']=='$1'),''))"; }

echo "== 1. audit table demo.orders_insights.cascade_audit (idempotent) =="
curl -s -X POST "$API/tables" -H "X-API-Key: $DEMO3_API_KEY" -H 'Content-Type: application/json' -d '{
  "catalog":{"name":"demo"},"namespace":{"name":"orders_insights","quality":"gold"},
  "table":{"name":"cascade_audit","fields":[
    {"name":"stage","data_type":"string"},
    {"name":"correlation_id","data_type":"string"},
    {"name":"table_id","data_type":"string"},
    {"name":"metric","data_type":"double"},
    {"name":"detail","data_type":"string"},
    {"name":"recorded_ts","data_type":"timestamp"}]}}' -o /dev/null -w '   tables POST -> %{http_code}\n' || true
  # NOTE recorded_ts is timestamp: JSON ingest INFERS an ISO-8601 string value as
  # timestamp, so a `string` column would 500 on append (Mismatch in fields — the
  # real platform bug, WS ticket 9034af05). timestamp here makes inference match.

echo "== 2. generator key Secret + seed ConfigMap =="
$KUBECTL create secret generic demo3-generator-key -n "$NS" \
  --from-literal=API_KEY="$DEMO3_API_KEY" --dry-run=client -o yaml | $KUBECTL apply -f -
$KUBECTL create configmap demo3-orders-seed -n "$NS" \
  --from-file=orders-seed.ndjson="$HERE/orders-seed.ndjson" --dry-run=client -o yaml | $KUBECTL apply -f -

echo "== 3. create the 3 cascade reactions, threading each id into the next =="
LIST=$(curl -s -H "Authorization: Bearer $ADMIN_JWT" "$REACTION_API/reactions")

R1=$(echo "$LIST" | findid "Cascade-Stage-A-Profiler-D3")
if [ -z "$R1" ]; then
  R1=$(curl -s -X POST "$REACTION_API/reactions" -H "Authorization: Bearer $ADMIN_JWT" \
    -H 'Content-Type: application/json' -d @"$HERE/reaction-r1.json" | jqid)
fi
[ -n "$R1" ] || { echo "FATAL: R1 id empty"; exit 1; }
echo "   R1 Stage-A = $R1"

R2=$(echo "$LIST" | findid "Cascade-Stage-B-CostWatchdog-D3")
if [ -z "$R2" ]; then
  R2=$(sed "s/__UPSTREAM__/$R1/" "$HERE/reaction-r2.json" \
    | curl -s -X POST "$REACTION_API/reactions" -H "Authorization: Bearer $ADMIN_JWT" \
      -H 'Content-Type: application/json' -d @- | jqid)
fi
[ -n "$R2" ] || { echo "FATAL: R2 id empty"; exit 1; }
echo "   R2 Stage-B = $R2  (matches data.reaction_id=$R1)"

R3=$(echo "$LIST" | findid "Cascade-Stage-C-Steward-D3")
if [ -z "$R3" ]; then
  R3=$(sed "s/__UPSTREAM__/$R2/" "$HERE/reaction-r3.json" \
    | curl -s -X POST "$REACTION_API/reactions" -H "Authorization: Bearer $ADMIN_JWT" \
      -H 'Content-Type: application/json' -d @- | jqid)
fi
[ -n "$R3" ] || { echo "FATAL: R3 id empty"; exit 1; }
echo "   R3 Stage-C = $R3  (matches data.reaction_id=$R2)"

echo "== 4. ARM downstream-first (R3, R2, then R1) so no cascade event is dropped =="
for RID in "$R3" "$R2" "$R1"; do
  curl -s -X POST "$REACTION_API/reactions/$RID/arm" -H "Authorization: Bearer $ADMIN_JWT" \
    | python3 -c 'import sys,json;d=json.load(sys.stdin);print("   armed:",d.get("name"),d.get("status"))'
done

echo "== 5. generator CronJob (starts the pipeline trigger, */10) =="
$KUBECTL apply -f "$HERE/cronjob.yaml"
echo "== done — cascade R1=$R1 R2=$R2 R3=$R3 armed; generator scheduled. =="
