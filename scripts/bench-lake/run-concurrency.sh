#!/usr/bin/env bash
# Run the CAT-263 concurrency ladders (engine × mix) with the cluster collector.
# Usage: scripts/bench-lake/run-concurrency.sh <label> [engine:mix ...]
#   e.g. scripts/bench-lake/run-concurrency.sh baseline
#        scripts/bench-lake/run-concurrency.sh qs1 datafusion:light datafusion:heavy
set -euo pipefail
LABEL="${1:?usage: run-concurrency.sh <label> [engine:mix ...]}"; shift || true
COMBOS=("$@"); [[ ${#COMBOS[@]} -eq 0 ]] && COMBOS=(datafusion:light datafusion:heavy duckdb:light duckdb:heavy)
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; ROOT="$(cd "$HERE/../.." && pwd)"
OUTDIR="$ROOT/docs/query-scale-out/results/$LABEL"; mkdir -p "$OUTDIR"
( cd "$HERE" && shasum -a 256 k6-concurrency.js collect-cluster.sh run-concurrency.sh ) > "$OUTDIR/harness.sha256"
git -C "$ROOT" rev-parse HEAD > "$OUTDIR/git-sha.txt"
for combo in "${COMBOS[@]}"; do
  engine="${combo%%:*}"; mix="${combo##*:}"; tag="$engine-$mix"
  echo "=== $LABEL $tag $(date -u +%FT%TZ)"
  "$HERE/collect-cluster.sh" "$OUTDIR/$tag-cluster.csv" 15 & col=$!
  k6 run --quiet -e ENGINE="$engine" -e MIX="$mix" -e OUT="$OUTDIR/$tag.json" ${K6_EXTRA:-} \
    "$HERE/k6-concurrency.js" 2>&1 | tee "$OUTDIR/$tag.log" || echo "k6 exited non-zero for $tag"
  kill "$col" 2>/dev/null || true; wait "$col" 2>/dev/null || true
  sleep "${COOLDOWN:-30}"
done
echo "done → $OUTDIR"
