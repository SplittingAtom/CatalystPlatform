#!/usr/bin/env bash
# ── Catalyst Foundry performance benchmark — FROZEN CONTRACT ──────────────────
# Frozen after Cycle 0. Re-measuring on a changed contract is INVALID; if a
# change is unavoidable, bump CONTRACT_VERSION and re-baseline (note it in the
# cycle report). Numbers are copied from tool output, never estimated.
#
# This file is sourced by the runners; it defines *what* is measured, not how.
set -euo pipefail

CONTRACT_VERSION="1.0.0"

# ── Hosts ────────────────────────────────────────────────────────────────────
FOUNDRY_HOST="${FOUNDRY_HOST:-https://foundry.atom.splittingatom.io}"   # UI + /bff (BFF)
API_HOST="${API_HOST:-https://catalyst-api.atom.splittingatom.io}"      # datalake API (login + health)
MODELS_HOST="${MODELS_HOST:-https://models.atom.splittingatom.io}"      # Model Gateway

# ── Auth: bench user (creds from env or scripts/bench/.env — NEVER hardcoded) ─
BENCH_EMAIL="${BENCH_EMAIL:-}"
BENCH_PASSWORD="${BENCH_PASSWORD:-}"

# ── Concurrency policy ───────────────────────────────────────────────────────
# Single-node k3s serving live traffic. Read endpoints are safe at modest VUs.
# The two capacity endpoints fan out to Prometheus (8 sequential scalars each),
# so they run at LOWER concurrency to avoid saturating Prom on the live cluster.
DURATION="${DURATION:-30s}"        # steady-state measure window per endpoint
LIGHT_VUS="${LIGHT_VUS:-20}"       # cheap JSON endpoints
HEAVY_VUS="${HEAVY_VUS:-10}"       # Prometheus-fan-out endpoints
PREWARM="${PREWARM:-12}"           # warm-up requests before each measured run
SUMMARY_TREND_STATS="avg,min,med,p(90),p(95),p(99),max"

# ── FROZEN backend endpoint set ──────────────────────────────────────────────
# Format:  name | method | host_var | path | auth(yes/no) | vus_class(light/heavy)
# {RID} is substituted at runtime with the recorded sample runtime id.
# {ORG} is substituted with the recorded sample org (workspace_rollup — only
# runs if a resolvable org fixture exists; excluded from the frozen set below
# because live runtimes currently carry a null project_ref).
read -r -d '' BACKEND_ENDPOINTS <<'EOF' || true
list_runtimes      | GET | FOUNDRY_HOST | /bff/runtimes                                          | yes | light
list_workspaces    | GET | FOUNDRY_HOST | /bff/workspaces                                        | yes | light
capacity_native    | GET | FOUNDRY_HOST | /bff/capacity                                          | yes | heavy
capacity_named     | GET | FOUNDRY_HOST | /bff/metrics/query?query=cluster_capacity              | yes | heavy
runtime_series     | GET | FOUNDRY_HOST | /bff/runtimes/{RID}/metrics/series?query=runtime_cpu&window=1h | yes | light
api_health         | GET | API_HOST     | /health                                                | no  | light
EOF

# ── Target metric set (tracked baseline→final across all cycles) ─────────────
# Backend:  <name>_p50, <name>_p95, <name>_p99, <name>_rps, <name>_err  (per endpoint above)
# Provision: provision_ready_p50/p95 (POST→ready), delete_p50/p95
# UI (CWV):  P1/P2/P3/P4 x {LCP, INP, CLS, FCP, TBT}  (desktop + mobile, cold+warm)
# Operability: scorecard High/Med/Low counts + reconciler k8s-calls-per-sweep
