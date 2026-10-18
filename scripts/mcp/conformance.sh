#!/usr/bin/env bash
# Run the official MCP conformance suite against catalyst-mcp (CAT-223).
#
# Builds the binary, starts it against a stub API, runs the pinned CLI with
# --requirements for 2026-07-28 and 2025-11-25, and gates the results at check
# level (scripts/mcp/conformance_gate.py + mcp/conformance/expected-failures.yaml).
#
#   scripts/mcp/conformance.sh [output-dir]
#
# Needs: go (mcp/go.mod toolchain), node + npm, python3 with pyyaml.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT="${1:-$(mktemp -d)}"
STUB_PORT="${STUB_PORT:-18000}"
MCP_PORT="${MCP_PORT:-18819}"
PROXY_PORT="${PROXY_PORT:-18820}"
# A CI-only credential: the stub API's introspect answers active for it alone.
export CONFORMANCE_KEY="sk_live_conformance_ci_only"
REVISIONS=(2026-07-28 2025-11-25)
mkdir -p "$OUT"

pids=()
cleanup() { for p in "${pids[@]:-}"; do kill "$p" 2>/dev/null || true; done; }
trap cleanup EXIT

(cd "$ROOT/mcp/conformance" && npm ci --silent --no-audit --no-fund --ignore-scripts)
(cd "$ROOT/mcp" && go build -o "$OUT/catalyst-mcp" ./cmd/catalyst-mcp && go build -o "$OUT/authproxy" ./cmd/conformance-authproxy)

STUB_PORT="$STUB_PORT" python3 -I "$ROOT/mcp/conformance/stub_api.py" &
pids+=($!)
# The suite fires hundreds of requests from one principal: lift the per-pod
# rate limit so it tests the protocol (the limits have their own tests).
MCP_RATE_LIMIT_RPS=1000 MCP_RATE_LIMIT_BURST=1000 \
MCP_PROXY_BASE_URL="http://127.0.0.1:$STUB_PORT" MCP_HOST=127.0.0.1 MCP_PORT="$MCP_PORT" \
  "$OUT/catalyst-mcp" >"$OUT/catalyst-mcp.log" 2>&1 &
pids+=($!)
# The conformance CLI cannot send credentials; the proxy adds CONFORMANCE_KEY.
"$OUT/authproxy" -listen "127.0.0.1:$PROXY_PORT" -target "http://127.0.0.1:$MCP_PORT" >"$OUT/authproxy.log" 2>&1 &
pids+=($!)

for _ in $(seq 1 50); do
  curl -fs "http://127.0.0.1:$MCP_PORT/readyz" >/dev/null && break
  sleep 0.2
done
curl -fs "http://127.0.0.1:$MCP_PORT/readyz" >/dev/null || { echo "catalyst-mcp did not become ready"; cat "$OUT/catalyst-mcp.log"; exit 1; }
# Unauthenticated requests must be refused (CAT-224) before we test through the proxy.
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$MCP_PORT/mcp" -H 'Content-Type: application/json' -d '{}')
[ "$code" = 401 ] || { echo "expected 401 without a credential, got $code"; exit 1; }
# Readiness must come from OUR processes, not something already on the ports.
for p in "${pids[@]}"; do kill -0 "$p" 2>/dev/null || { echo "a test process exited (port in use?)"; cat "$OUT/catalyst-mcp.log"; exit 1; }; done

CLI="$ROOT/mcp/conformance/node_modules/.bin/conformance"
REQ="$ROOT/mcp/conformance/node_modules/@modelcontextprotocol/conformance/requirements"
status=0
for rev in "${REVISIONS[@]}"; do
  # The CLI exits non-zero on any failure; the check-level gate decides.
  "$CLI" server --url "http://127.0.0.1:$PROXY_PORT/mcp" --requirements "$rev" -o "$OUT/$rev" >"$OUT/$rev.log" 2>&1 || true
  python3 "$ROOT/scripts/mcp/conformance_gate.py" --revision "$rev" --results "$OUT/$rev" --requirements "$REQ" || status=1
done
echo "conformance results: $OUT"
exit "$status"
