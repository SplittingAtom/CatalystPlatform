#!/usr/bin/env bash
# ── Event-driven path metrics collector (Demos & Soak, spec 027664d7) ─────────
# Snapshots the event → dispatch → agent → gateway path from the FROZEN sources:
#   * Prometheus (LAN NodePort) for stream lengths, event throughput, agent fleet,
#     spawn/run latency histograms, cluster, SSE.
#   * Valkey (via compute1) for consumer-group drain lag on events:all.
#   * App DB (via compute1) for the reaction fleet + in-flight agents.
#
# Reproducible-or-it-didn't-happen: writes raw key=value to
#   docs/demos/results/<label>/event-metrics.env
# and echoes a summary. Every number is a real query; empty → "na" (never faked).
#
#   usage: ./event-metrics.sh <label>            e.g. ./event-metrics.sh baseline-idle
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
LABEL="${1:?usage: event-metrics.sh <label>}"
OUT_DIR="$REPO/docs/demos/results/$LABEL"; mkdir -p "$OUT_DIR"
OUT="$OUT_DIR/event-metrics.env"

PROM="${PROM:-http://192.168.1.80:30090}"
SSH_HOST="${SSH_HOST:-claude@compute1.atom.splittingatom.io}"
RATE_WIN="${RATE_WIN:-5m}"       # rate() window for throughput
HIST_WIN="${HIST_WIN:-30m}"      # histogram_quantile window for latencies

SHA="$(cd "$REPO" && git rev-parse --short HEAD)"
STAMP="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

# promq <promQL> -> a single scalar (sum of the vector's values), or "na".
promq() {
  local q="$1"
  curl -s -m 15 --data-urlencode "query=$q" "$PROM/api/v1/query" 2>/dev/null \
    | python3 -c '
import sys,json
try:
    d=json.load(sys.stdin); r=d["data"]["result"]
    if not r: print("na")
    else: print("%.4f" % sum(float(x["value"][1]) for x in r if x["value"][1] not in ("NaN","+Inf","-Inf")))
except Exception: print("na")'
}

# prom_by_label <metric> <label> -> "k=v;k=v" pairs (e.g. stream lengths)
prom_by_label() {
  local m="$1" lbl="$2"
  curl -s -m 15 --data-urlencode "query=$m" "$PROM/api/v1/query" 2>/dev/null \
    | python3 -c '
import sys,json
lbl=sys.argv[1]
try:
    d=json.load(sys.stdin)
    out=[]
    for x in d["data"]["result"]:
        out.append("%s=%s" % (x["metric"].get(lbl,"?"), x["value"][1]))
    print(";".join(sorted(out)) or "na")
except Exception: print("na")' "$lbl"
}

echo "# event-metrics label=$LABEL sha=$SHA at=$STAMP" > "$OUT"
echo "label=$LABEL"     >> "$OUT"
echo "sha=$SHA"         >> "$OUT"
echo "captured_at=$STAMP" >> "$OUT"
emit() { echo "$1=$2" >> "$OUT"; }

echo "── event-metrics [$LABEL] @ $SHA ──"

# ── 1. Stream lengths (Valkey, via Prometheus gauge) ─────────────────────────
emit stream_lengths "$(prom_by_label catalyst_events_stream_length stream)"

# ── 2. Event throughput ──────────────────────────────────────────────────────
emit events_published_per_s "$(promq "sum(rate(catalyst_events_published_total[$RATE_WIN]))")"
emit events_publish_errors  "$(promq "sum(catalyst_events_publish_errors_total)")"
emit models_events_per_min  "$(promq "sum(rate(catalyst_events_published_total{stream=\"events:models\"}[$RATE_WIN])) * 60")"

# ── 3. Agent fleet + latency ─────────────────────────────────────────────────
emit agent_active_runs      "$(promq "sum(catalyst_agent_active_runs)")"
emit agent_run_p95_s        "$(promq "histogram_quantile(0.95, sum(rate(catalyst_agent_run_duration_seconds_bucket[$HIST_WIN])) by (le))")"
emit spawn_provision_p95_s  "$(promq "histogram_quantile(0.95, sum(rate(catalyst_compute_workspace_provisioning_seconds_bucket[$HIST_WIN])) by (le))")"
emit workspace_pods         "$(promq "max(catalyst_compute_workspace_pods)")"
# max by(status) dedups the identical DB-backed gauge across the 3 compute replicas.
emit compute_workspaces     "$(prom_by_label "max by (status) (catalyst_compute_workspaces)" status)"
emit quota_rejections       "$(promq "sum(catalyst_compute_quota_rejections_total)")"
emit sse_connections        "$(promq "sum(catalyst_sse_connections_active)")"

# ── 5. Cluster ───────────────────────────────────────────────────────────────
emit node_cpu_busy_pct      "$(promq "100 - (avg(rate(node_cpu_seconds_total{mode=\"idle\"}[$RATE_WIN])) * 100)")"
emit node_mem_used_pct      "$(promq "avg((1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes))) * 100")"

# ── 6. Drain lag + reaction/agent fleet (Valkey + App DB, via compute1) ──────
REMOTE=$(ssh "$SSH_HOST" 'bash -s' <<"EOSSH" 2>/dev/null || true
set -e
# events:all consumer-group lag (drain lag proxy — undelivered entries per group)
GLAG=$(sudo kubectl exec -i -n catalyst valkey-0 -- redis-cli -n 1 XINFO GROUPS events:all </dev/null 2>/dev/null \
  | awk '/^name$/{getline n} /^lag$/{getline l; print n"="l}' | paste -sd';' -)
[ -z "$GLAG" ] && GLAG="na"
EALL=$(sudo kubectl exec -i -n catalyst valkey-0 -- redis-cli -n 1 XLEN events:all </dev/null 2>/dev/null || echo na)
# reactions by status + in-flight agents
RX=$(sudo kubectl exec -i -n catalyst supabase-db-0 -- psql -U supabase -d supabase -t -A -F= \
  -c "SELECT status, count(*) FROM compute.reactions GROUP BY status" </dev/null 2>/dev/null | paste -sd';' -)
[ -z "$RX" ] && RX="none"
AG=$(sudo kubectl exec -i -n catalyst supabase-db-0 -- psql -U supabase -d supabase -t -A \
  -c "SELECT count(*) FROM compute.compute_workspaces WHERE agent_state IN ('pending','running')" </dev/null 2>/dev/null || echo na)
# active agent-tier gateway keys (TPM/RPM tiering source)
VK=$(sudo kubectl exec -i -n catalyst supabase-db-0 -- psql -U supabase -d supabase -t -A \
  -c "SELECT key_type||'='||count(*) FROM models.catalyst_virtual_keys WHERE status='active' GROUP BY key_type" </dev/null 2>/dev/null | paste -sd';' -)
[ -z "$VK" ] && VK="none"
echo "drain_group_lag=$GLAG"
echo "events_all_xlen=$EALL"
echo "reactions_by_status=$RX"
echo "agents_in_flight=$AG"
echo "active_virtual_keys=$VK"
EOSSH
)
echo "$REMOTE" | while IFS= read -r line; do [ -n "$line" ] && echo "$line" >> "$OUT"; done

echo "── wrote $OUT ──"
grep -vE '^#' "$OUT"
