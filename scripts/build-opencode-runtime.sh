#!/bin/bash
# Build + push the opencode agent runtime images to the Forgejo OCI registry.
#
# ONE shared image (workspace-opencode) backs both Container definitions
# (opencode-web, opencode-tui). It builds FROM the python3.12-ds base, which
# this script builds and pushes first.
#
# The legacy localhost:30500 in-cluster registry is NOT used here — images go
# to git.atom.splittingatom.io/catalyst-containers, which every node can pull
# (matches core/compute/config.py COMPUTE_IMAGE_REGISTRY).
#
# Run on the build host, compute5, after rsync'ing the source there (it has
# the large root disk; do not build on compute1, the control plane):
#   ssh claude@compute5.atom.splittingatom.io
#   cd ~/catalyst-src
#   # one-time: authenticate docker to the Forgejo registry
#   #   sudo docker login git.atom.splittingatom.io
#   ./scripts/build-opencode-runtime.sh
#
# Idempotent — safe to re-run.
set -euo pipefail

SRC_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REGISTRY="${COMPUTE_IMAGE_REGISTRY:-git.atom.splittingatom.io/catalyst-containers}"
RUNTIMES_DIR="${SRC_ROOT}/docker/compute-runtimes"

echo "==> Source root: ${SRC_ROOT}"
echo "==> Registry:    ${REGISTRY}"

# 1) Shared data-science base -------------------------------------------------
BASE_TAG="${REGISTRY}/python3.12-ds:latest"
echo ""
echo "==> Building base image: ${BASE_TAG}"
sudo docker build \
    -t "${BASE_TAG}" \
    -f "${RUNTIMES_DIR}/python3.12-ds/Dockerfile" \
    "${RUNTIMES_DIR}/python3.12-ds"
sudo docker push "${BASE_TAG}"

# 2) opencode agent image (FROM the base) ------------------------------------
OPENCODE_TAG="${REGISTRY}/workspace-opencode:latest"
echo ""
echo "==> Building opencode image: ${OPENCODE_TAG}"
sudo docker build \
    -t "${OPENCODE_TAG}" \
    -f "${RUNTIMES_DIR}/opencode/Dockerfile" \
    "${RUNTIMES_DIR}/opencode"
sudo docker push "${OPENCODE_TAG}"

# 3) Verify env hygiene (DoD 6 / opencode-p12-t1 ac-3): no baked secret or URL.
# Whitelist benign vars inherited from the python/debian base (GPG_KEY and
# PYTHON_SHA256 are PUBLIC fingerprints, not credentials) and our own non-secret
# config-path vars; anything else that looks like a credential value or a URL
# fails the build.
echo ""
echo "==> Env hygiene check (image config must carry no secret/URL)…"
BENIGN='^(PATH|LANG|LC_ALL|DEBIAN_FRONTEND|PIP_[A-Z_]+|GPG_KEY|PYTHON_VERSION|PYTHON_SHA256|NODE_VERSION|OPENCODE_CONFIG|OPENCODE_DISABLE_AUTOUPDATE|XDG_[A-Z_]+)='
if sudo docker inspect "${OPENCODE_TAG}" \
     --format '{{range .Config.Env}}{{println .}}{{end}}' \
   | grep -Ev "${BENIGN}" \
   | grep -Ei 'key|secret|token|password|https?://' ; then
    echo "FATAL: image config env contains a secret or URL — see above." >&2
    exit 1
fi
echo "    OK — no baked secret/URL in image config env."

cat <<EOF

==============================================================
  opencode runtime images pushed.
==============================================================
  base:     ${BASE_TAG}
  opencode: ${OPENCODE_TAG}

Next:
  1. Register the Container definitions (idempotent; on compute1, the only
     node with kubectl):
       sudo kubectl exec -i supabase-db-0 -n catalyst -- \\
         psql -U supabase -d supabase -v ON_ERROR_STOP=1 \\
         < docker/supabase/migrations/add_opencode_runtimes.sql
  2. Ensure the API/compute deployments carry the new agent env
     (COMPUTE_FOUNDRY_API_URL is defaulted; COMPUTE_MCP_URL optional) and
     that the 'mcp_enabled' feature flag is ON so the /mcp mount serves.
  3. Provision 'opencode (Agent · TUI)' from a Project page and open it.
EOF
