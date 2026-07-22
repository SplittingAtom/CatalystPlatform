#!/usr/bin/env bash
# Provision/lifecycle micro-benchmark (MUTATING — creates real k8s resources).
# Measures the code-bound create path: POST /runtimes → 201 (the ~15 synchronous
# k8s calls in the request path) and DELETE → 204. Runs SEQUENTIALLY at low N
# with guaranteed teardown so it never destabilizes the single-node cluster.
#
# POST→201 is the code-optimizable metric (call chain). POST→ready is infra-bound
# (scheduling + image pull + PVC) and recorded separately as a reference only.
#
#   usage: run-provision.sh <cycle> [N] [owner/repo]
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
# shellcheck disable=SC1091
[ -f "$HERE/.env" ] && set -a && . "$HERE/.env" && set +a
. "$HERE/config.sh"

CYCLE="${1:?usage: run-provision.sh <cycle> [N] [owner/repo]}"
N="${2:-3}"
PROJECT="${3:-${BENCH_PROJECT:-}}"
OUTDIR="$REPO/docs/perf/results/cycle-$CYCLE/provision"
mkdir -p "$OUTDIR"

TOKFILE="${TMPDIR:-/tmp}/.catalyst_bench_jwt"
"$HERE/mint-token.sh" "$TOKFILE" >&2
TOKEN="$(cat "$TOKFILE")"
AUTH=(-H "Authorization: Bearer $TOKEN")

if [ -z "$PROJECT" ]; then
  echo "ERROR: set BENCH_PROJECT=owner/repo (a project the bench user owns)" >&2
  exit 2
fi
OWNER="${PROJECT%%/*}"; REPO_N="${PROJECT##*/}"
BASE="$FOUNDRY_HOST/bff/projects/$OWNER/$REPO_N/runtimes"

echo "provision bench: N=$N project=$PROJECT" >&2
echo "iter,post_201_ms,delete_204_ms,post_http,delete_http" > "$OUTDIR/summary.csv"
created=()

cleanup() {
  for id in "${created[@]:-}"; do
    [ -z "$id" ] && continue
    curl -s -o /dev/null "${AUTH[@]}" -X DELETE "$FOUNDRY_HOST/bff/runtimes/$id" || true
  done
}
trap cleanup EXIT

for i in $(seq 1 "$N"); do
  body="{\"container\":\"${BENCH_CONTAINER:-jupyterlab}\",\"name\":\"bench-c${CYCLE}-${i}\"}"
  # POST → 201 latency (synchronous create chain)
  r="$(curl -s -w '\n%{http_code} %{time_total}' --max-time 120 "${AUTH[@]}" \
      -H 'Content-Type: application/json' -X POST "$BASE" -d "$body")"
  meta="$(printf '%s' "$r" | tail -1)"; json="$(printf '%s' "$r" | sed '$d')"
  phttp="$(echo "$meta" | awk '{print $1}')"; pms="$(echo "$meta" | awk '{printf "%.1f", $2*1000}')"
  id="$(printf '%s' "$json" | jq -r '.id // .runtime.id // empty')"
  [ -n "$id" ] && created+=("$id")

  # DELETE → 204 latency
  dms="NA"; dhttp="NA"
  if [ -n "$id" ]; then
    d="$(curl -s -o /dev/null -w '%{http_code} %{time_total}' --max-time 60 "${AUTH[@]}" -X DELETE "$FOUNDRY_HOST/bff/runtimes/$id")"
    dhttp="$(echo "$d" | awk '{print $1}')"; dms="$(echo "$d" | awk '{printf "%.1f", $2*1000}')"
    # remove from cleanup list (already deleted)
    created=("${created[@]/$id}")
  fi
  echo "$i,$pms,$dms,$phttp,$dhttp" | tee -a "$OUTDIR/summary.csv"
done

echo "provision results -> $OUTDIR/summary.csv" >&2
