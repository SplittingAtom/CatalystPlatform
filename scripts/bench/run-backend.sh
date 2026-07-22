#!/usr/bin/env bash
# Run the frozen backend endpoint set with k6 and save raw + summarized results.
#   usage: run-backend.sh <cycle-number>
# Produces:
#   docs/perf/results/cycle-N/backend/<name>.json   (full k6 export)
#   docs/perf/results/cycle-N/backend/summary.txt    (one compact line/endpoint)
#   docs/perf/results/cycle-N/backend/summary.csv    (machine-readable deltas)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
# shellcheck disable=SC1091
[ -f "$HERE/.env" ] && set -a && . "$HERE/.env" && set +a
. "$HERE/config.sh"

CYCLE="${1:?usage: run-backend.sh <cycle>}"
OUTDIR="$REPO/docs/perf/results/cycle-$CYCLE/backend"
mkdir -p "$OUTDIR"
: > "$OUTDIR/summary.txt"
echo "endpoint,n,rps,err_pct,p50_ms,p95_ms,p99_ms,max_ms" > "$OUTDIR/summary.csv"

TOKFILE="${TMPDIR:-/tmp}/.catalyst_bench_jwt"
"$HERE/mint-token.sh" "$TOKFILE" >&2
TOKEN="$(cat "$TOKFILE")"

# Resolve a stable sample runtime id (first ready, else first).
RID="$(curl -s --max-time 20 -H "Authorization: Bearer $TOKEN" "$FOUNDRY_HOST/bff/runtimes" \
  | jq -r '[.[] | select(.status=="ready")][0].id // .[0].id // empty')"
echo "sample RID=${RID:0:8}…" >&2

run_one() {
  local name="$1" method="$2" hostvar="$3" path="$4" auth="$5" vclass="$6"
  local host="${!hostvar}"
  path="${path//\{RID\}/$RID}"
  local url="$host$path"
  local vus="$LIGHT_VUS"; [ "$vclass" = "heavy" ] && vus="$HEAVY_VUS"
  local tok=""; [ "$auth" = "yes" ] && tok="$TOKEN"

  # Warm up (avoid cold-start artifacts — cold outliers proven to distort).
  for _ in $(seq 1 "$PREWARM"); do
    curl -s -o /dev/null --max-time 30 ${tok:+-H "Authorization: Bearer $tok"} "$url" || true
  done

  URL="$url" TOKEN="$tok" VUS="$vus" DURATION="$DURATION" NAME="$name" \
    OUT="$OUTDIR/$name.json" k6 run --quiet "$HERE/k6-backend.js" \
    > "$OUTDIR/$name.stdout" 2>&1 || echo "  (k6 non-zero for $name — see $name.stdout)" >&2

  # Extract compact stats from the JSON export.
  if [ -s "$OUTDIR/$name.json" ]; then
    jq -r --arg n "$name" '
      .metrics.http_req_duration.values as $d |
      ($n) + " n=" + (.metrics.http_reqs.values.count|tostring)
        + " rps=" + (.metrics.http_reqs.values.rate|(.*10|round/10|tostring))
        + " err=" + ((.metrics.http_req_failed.values.rate // 0)*100|(.*100|round/100|tostring)) + "%"
        + " p50=" + ($d.med|(.*10|round/10|tostring)) + "ms"
        + " p95=" + ($d["p(95)"]|(.*10|round/10|tostring)) + "ms"
        + " p99=" + ($d["p(99)"]|(.*10|round/10|tostring)) + "ms"
        + " max=" + ($d.max|(.*10|round/10|tostring)) + "ms"
    ' "$OUTDIR/$name.json" | tee -a "$OUTDIR/summary.txt"
    jq -r --arg n "$name" '
      .metrics.http_req_duration.values as $d |
      [$n, .metrics.http_reqs.values.count, (.metrics.http_reqs.values.rate|(.*10|round/10)),
       ((.metrics.http_req_failed.values.rate // 0)*100|(.*100|round/100)),
       ($d.med|(.*10|round/10)), ($d["p(95)"]|(.*10|round/10)),
       ($d["p(99)"]|(.*10|round/10)), ($d.max|(.*10|round/10))] | @csv
    ' "$OUTDIR/$name.json" >> "$OUTDIR/summary.csv"
  else
    echo "$name  NO_RESULT (see $name.stdout)" | tee -a "$OUTDIR/summary.txt"
  fi
}

while IFS='|' read -r name method hostvar path auth vclass; do
  name="$(echo "$name" | xargs)"; [ -z "$name" ] && continue
  run_one "$name" "$(echo "$method"|xargs)" "$(echo "$hostvar"|xargs)" \
          "$(echo "$path"|xargs)" "$(echo "$auth"|xargs)" "$(echo "$vclass"|xargs)"
done <<< "$BACKEND_ENDPOINTS"

echo "" >&2
echo "backend results -> $OUTDIR/summary.txt" >&2
