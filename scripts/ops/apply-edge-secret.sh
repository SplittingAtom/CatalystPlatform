#!/usr/bin/env bash
# Provision the edge-attestation secret (CAT-204) and, optionally, the
# hash-mask salt (M3). Run by the owner ON compute1 (needs sudo kubectl);
# never run by an agent. Idempotent: an existing Secret is reused, so the
# Traefik Middleware is always rendered from the live value.
#
#   ./apply-edge-secret.sh            # edge secret + Middleware
#   WITH_MASKING_SALT=1 ./apply-edge-secret.sh   # also create the masking salt
#
# After the first run, roll out so pods pick the secret up (env is read at
# start): api, duckdb-query, flight-rust, mcp, foundry-mcp (and scheduler-worker
# for the salt). Order: this script FIRST, then apply k8s/ingress/*.yaml (the
# Ingress references the Middleware; without it the routes 404).
# Rotating the edge secret: delete the Secret, re-run, restart the pods.
set -euo pipefail

NS="${NS:-catalyst}"
KUBECTL="${KUBECTL:-sudo kubectl}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TEMPLATE="${HERE}/../../k8s/ingress/edge-attest-middleware.yaml.template"

ensure_secret() { # name key generator-command
  local name="$1" key="$2" gen="$3"
  if ${KUBECTL} get secret "${name}" -n "${NS}" >/dev/null 2>&1; then
    echo "secret ${name} exists; reusing"
  else
    ${KUBECTL} create secret generic "${name}" -n "${NS}" \
      --from-literal="${key}=$(eval "${gen}")"
    echo "created secret ${name}"
  fi
}

ensure_secret catalyst-edge-proxy secret 'openssl rand -hex 32'

# Traefik's headers middleware cannot read Secrets: render the literal value.
EDGE="$(${KUBECTL} get secret catalyst-edge-proxy -n "${NS}" -o jsonpath='{.data.secret}' | base64 -d)"
[ -n "${EDGE}" ] || { echo "edge secret is empty" >&2; exit 1; }
# hex only (openssl rand -hex): safe to substitute without escaping.
printf '%s' "${EDGE}" | grep -Eq '^[0-9a-f]+$' || { echo "edge secret is not hex" >&2; exit 1; }
sed "s/__EDGE_PROXY_SECRET__/${EDGE}/" "${TEMPLATE}" | ${KUBECTL} apply -f -

# --- Optional: hash-mask salt (security review M3) ---------------------------
# WARNING: changing the salt changes ALL hashed mask outputs. Create it once,
# before relying on hashed values; never rotate casually.
if [ "${WITH_MASKING_SALT:-0}" = "1" ]; then
  ensure_secret catalyst-masking-salt salt 'openssl rand -hex 32'
fi
echo "done. Roll out api, duckdb-query, flight-rust, mcp, foundry-mcp (+ scheduler-worker for the salt)."
