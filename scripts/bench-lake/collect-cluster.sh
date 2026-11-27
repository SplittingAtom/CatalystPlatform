#!/usr/bin/env bash
# Catalyst query scale-out — cluster snapshot collector (CAT-263).
#
# Samples query-serving pods every INTERVAL seconds while a k6 ladder runs:
# per-pod CPU/memory (kubectl top), restart counts and last-termination reason
# (OOMKilled shows up here), and node placement. Writes CSV to $1.
#
# Usage: scripts/bench-lake/collect-cluster.sh out.csv [interval_s] &
#        ... run k6 ...; kill %1
set -uo pipefail

OUT="${1:?usage: collect-cluster.sh out.csv [interval]}"
INTERVAL="${2:-15}"
SSH_HOST="${SSH_HOST:-claude@compute1.atom.splittingatom.io}"
# Pods whose name starts with one of these are sampled.
PODS_RE="${PODS_RE:-^(api|flight-rust|duckdb-query)-}"

echo "ts,pod,node,cpu_m,mem_mi,restarts,last_reason" > "$OUT"
while true; do
  ssh -o ConnectTimeout=10 "$SSH_HOST" "PODS_RE='$PODS_RE' bash -s" <<'REMOTE' >> "$OUT" 2>/dev/null
ts=$(date -u +%Y-%m-%dT%H:%M:%SZ)
declare -A cpu mem
while read -r name c m; do cpu[$name]=${c%m}; mem[$name]=${m%Mi}; done < <(
  sudo kubectl top pods -n catalyst --no-headers 2>/dev/null | grep -E "$PODS_RE")
sudo kubectl get pods -n catalyst --no-headers \
  -o custom-columns='N:.metadata.name,NODE:.spec.nodeName,R:.status.containerStatuses[0].restartCount,REASON:.status.containerStatuses[0].lastState.terminated.reason' \
  | grep -E "$PODS_RE" | while read -r name node restarts reason; do
    echo "$ts,$name,${node%%.*},${cpu[$name]:-},${mem[$name]:-},$restarts,${reason/<none>/}"
  done
REMOTE
  sleep "$INTERVAL"
done
