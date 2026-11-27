#!/usr/bin/env bash
# CAT-258: is DataFusion traffic spread across flight-rust replicas?
#
# Drives DataFusion queries down ONE path for DURATION seconds, then counts the
# "HTTP query:" log line each flight-rust pod wrote in that window and prints
# each pod's share vs the mean.
#
#   traefik  k6 -> https://catalyst-flight… (external path, Traefik LB)
#   mcp      N concurrent MCP query_sql_datafusion calls -> catalyst-mcp ->
#            http://flight-rust:8817 (in-cluster ClusterIP path)
#
# Usage: flight-distribution.sh traefik|mcp [duration_s=120] [concurrency]
# mcp mode needs MCP_API_KEY (a pk_live_ key for the bench user).
set -euo pipefail
MODE="${1:?traefik|mcp}"; DURATION="${2:-120}"
SSH_HOST="${SSH_HOST:-claude@compute1.atom.splittingatom.io}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SQL='SELECT year_id, count(*) AS n FROM mlb.lahman.batting GROUP BY year_id ORDER BY year_id DESC LIMIT 5'

case "$MODE" in
  traefik)
    VUS="${3:-16}"
    k6 run --quiet -e ENGINE=datafusion -e MIX=light -e STEPS="$VUS" -e STEP_SECONDS="$DURATION" \
      -e OUT=/dev/null "$HERE/k6-concurrency.js" | grep "VU " ;;
  mcp)
    : "${MCP_API_KEY:?set MCP_API_KEY}"
    CONC="${3:-4}"; MCP_URL="${MCP_URL:-https://catalyst-api.atom.splittingatom.io/mcp/}"
    python3 - "$MCP_URL" "$DURATION" "$CONC" "$SQL" <<'PY'
import json, os, sys, threading, time, urllib.request
url, duration, conc, sql = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
key = os.environ["MCP_API_KEY"]
body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": "query_sql_datafusion", "arguments": {"sql": sql}}}).encode()
stats = {"ok": 0, "err": 0}; lock = threading.Lock(); stop = time.time() + duration
def worker():
    while time.time() < stop:
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "X-API-Key": key, "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-11-25"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                good = r.status == 200 and b'"isError":true' not in r.read()
        except Exception:
            good = False; time.sleep(0.5)
        with lock: stats["ok" if good else "err"] += 1
threads = [threading.Thread(target=worker) for _ in range(conc)]
[t.start() for t in threads]; [t.join() for t in threads]
print(f"mcp calls: ok={stats['ok']} err={stats['err']} ({stats['ok']/duration:.1f}/s)")
PY
    ;;
  *) echo "unknown mode $MODE" >&2; exit 2 ;;
esac

WINDOW=$((DURATION + 15))
ssh "$SSH_HOST" "W=$WINDOW bash -s" <<'REMOTE'
pods=$(sudo kubectl get pods -n catalyst -l app.kubernetes.io/name=flight-rust -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.spec.nodeName}{"\n"}{end}')
total=0; declare -A cnt node
while read -r p n; do
  [ -z "$p" ] && continue
  c=$(sudo kubectl logs "$p" -n catalyst --since="${W}s" 2>/dev/null | grep -c "HTTP query:")
  cnt[$p]=$c; node[$p]=${n%%.*}; total=$((total + c))
done <<< "$pods"
n=${#cnt[@]}; mean=$(( n > 0 ? total / n : 0 ))
echo "flight-rust pods: $n  total queries: $total  mean/pod: $mean"
worst=0
for p in "${!cnt[@]}"; do
  dev=$(( mean > 0 ? (100 * (cnt[$p] - mean)) / mean : 0 ))
  [ ${dev#-} -gt $worst ] && worst=${dev#-}
  printf "  %-34s %-9s %6d  (%+d%% vs mean)\n" "$p" "${node[$p]}" "${cnt[$p]}" "$dev"
done
echo "max deviation from mean: ${worst}%"
REMOTE
