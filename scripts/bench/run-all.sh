#!/usr/bin/env bash
# One-command benchmark entry point for a cycle.
#   usage: BENCH_STAMP="<iso-ts>" ./run-all.sh <cycle-number>
# Runs: fixture snapshot → backend load tests (read-only, safe).
# Provision micro-bench (mutating) runs only when RUN_PROVISION=1.
# UI Core Web Vitals are captured separately via the web-perf tooling and
# dropped into docs/perf/results/cycle-N/ui/ (see README "UI CWV").
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CYCLE="${1:?usage: run-all.sh <cycle>}"

echo "══ Cycle $CYCLE benchmark ══"
echo "── fixture ──";   "$HERE/record-fixture.sh" "$CYCLE"
echo "── backend ──";   "$HERE/run-backend.sh"   "$CYCLE"
if [ "${RUN_PROVISION:-0}" = "1" ]; then
  echo "── provision (mutating) ──"; "$HERE/run-provision.sh" "$CYCLE" "${PROVISION_N:-3}"
else
  echo "── provision: SKIPPED (set RUN_PROVISION=1 to include) ──"
fi
echo "══ done — see docs/perf/results/cycle-$CYCLE/ ══"
