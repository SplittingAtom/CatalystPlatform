#!/usr/bin/env bash
# Catalyst lake-perf benchmark harness — shared config.
# Sourced by every runner. Values here are part of the FROZEN CONTRACT (Cycle 0).
set -euo pipefail

# --- Endpoints (public ingress) ---
export API="${API:-https://catalyst-api.atom.splittingatom.io}"
export FLIGHT_HTTP="${FLIGHT_HTTP:-https://catalyst-flight.atom.splittingatom.io}"
export FLIGHT_GRPC="${FLIGHT_GRPC:-grpc+tls://catalyst-flight.atom.splittingatom.io:443}"

# --- Auth (measure with enforcement ON) ---
export BENCH_EMAIL="${BENCH_EMAIL:-claude@splittingatom.com}"
export BENCH_PASSWORD="${BENCH_PASSWORD:-${CATALYST_TEST_PASSWORD:?set BENCH_PASSWORD or CATALYST_TEST_PASSWORD}}"

# --- Bench namespace prefix (NEVER touch prod namespaces) ---
export BENCH_CATALOG="${BENCH_CATALOG:-bench}"          # catalog.namespace strictly two-level
export BENCH_NS_PREFIX="${BENCH_NS_PREFIX:-bench_}"     # all bench namespaces start bench_

# --- Local staging for generated datasets (outside repo, stable across clears) ---
export BENCH_DATA_DIR="${BENCH_DATA_DIR:-$HOME/catalyst-bench-data}"

# --- Python (data stack lives in repo .venv) ---
# Guard BASH_SOURCE for robustness when sourced under zsh / set -u.
_cfg_src="${BASH_SOURCE[0]:-${(%):-%x}}"
REPO_ROOT="${REPO_ROOT:-$(cd "$(dirname "$_cfg_src")/../.." && pwd)}"
export REPO_ROOT
export BENCH_PY="${BENCH_PY:-$REPO_ROOT/.venv/bin/python}"

# --- Frozen run parameters (do not change mid-run) ---
export BENCH_VUS="${BENCH_VUS:-15}"
export BENCH_DURATION="${BENCH_DURATION:-60s}"
export BENCH_WARMUP="${BENCH_WARMUP:-10s}"

# --- Helper: mint a JWT, cache to $BENCH_DATA_DIR/.token (5-min freshness) ---
mint_token() {
  local tok_file="$BENCH_DATA_DIR/.token"
  mkdir -p "$BENCH_DATA_DIR"
  if [[ -f "$tok_file" ]] && [[ $(( $(date +%s) - $(stat -f %m "$tok_file" 2>/dev/null || echo 0) )) -lt 300 ]]; then
    cat "$tok_file"; return 0
  fi
  local jwt
  jwt=$(curl -s -m 15 -X POST "$API/auth/login" -H 'Content-Type: application/json' \
    -d "{\"email\":\"$BENCH_EMAIL\",\"password\":\"$BENCH_PASSWORD\"}" | jq -r '.access_token')
  if [[ -z "$jwt" || "$jwt" == "null" ]]; then echo "ERROR: token mint failed" >&2; return 1; fi
  printf '%s' "$jwt" > "$tok_file"; printf '%s' "$jwt"
}
export -f mint_token
