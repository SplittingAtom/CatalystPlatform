#!/usr/bin/env bash
# Record the exact cluster/fixture state + git SHA + tool versions for a cycle.
# Written to docs/perf/results/cycle-N/fixture.json so every benchmark run is
# reproducible: same commit, same fleet, same tools.
#   usage: record-fixture.sh <cycle-number> [out-dir]
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
CYCLE="${1:?usage: record-fixture.sh <cycle> [out-dir]}"
OUTDIR="${2:-$REPO/docs/perf/results/cycle-$CYCLE}"
mkdir -p "$OUTDIR"

SHA="$(cd "$REPO" && git rev-parse HEAD)"
BRANCH="$(cd "$REPO" && git rev-parse --abbrev-ref HEAD)"
K6V="$(k6 version 2>/dev/null | head -1)"
STAMP="${BENCH_STAMP:-unstamped}"   # caller passes an ISO ts (scripts can't call date deterministically)

SSH_HOST="${SSH_HOST:-claude@compute1.atom.splittingatom.io}"
CLUSTER_JSON="$(ssh -o ConnectTimeout=10 "$SSH_HOST" '
  rows=$(sudo kubectl exec supabase-db-0 -n catalyst -- psql -U supabase -d supabase -tAc \
    "select coalesce(json_object_agg(status,c),'"'"'{}'"'"') from (select status,count(*) c from compute.compute_workspaces group by status) t;" 2>/dev/null)
  ns=$(sudo kubectl get ns --no-headers 2>/dev/null | grep -cE "ws-|runtime-|foundry-")
  nodes=$(sudo kubectl get nodes --no-headers 2>/dev/null | wc -l | tr -d " ")
  pods=$(sudo kubectl get pods -n catalyst --no-headers 2>/dev/null | grep -c Running)
  printf "{\"runtime_rows\":%s,\"foundry_namespaces\":%s,\"nodes\":%s,\"catalyst_pods_running\":%s}" \
    "${rows:-null}" "${ns:-0}" "${nodes:-0}" "${pods:-0}"
' 2>/dev/null || echo '{}')"

cat > "$OUTDIR/fixture.json" <<JSON
{
  "cycle": $CYCLE,
  "timestamp": "$STAMP",
  "git_sha": "$SHA",
  "git_branch": "$BRANCH",
  "contract_version": "$(. "$HERE/config.sh" >/dev/null 2>&1; echo "${CONTRACT_VERSION:-unknown}")",
  "tools": { "k6": "$K6V", "hey": "$(hey 2>&1 | head -1 | tr -d '\"')", "ab": "present" },
  "cluster": $CLUSTER_JSON
}
JSON
echo "fixture recorded -> $OUTDIR/fixture.json"
cat "$OUTDIR/fixture.json"
