#!/bin/bash
# Build + push the Run-from-repo application runtime images to the Forgejo
# OCI registry.
#
# Two images back the builtin 'python-app' and 'node-app' Containers
# (supported_types: application). python-app layers on the python3.12-ds
# base, which this script builds and pushes first (same base the opencode
# runtime uses — rebuilding it here is idempotent).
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
#   ./scripts/build-app-runtimes.sh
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

# 2) python-app (FROM the base) ----------------------------------------------
PYTHON_APP_TAG="${REGISTRY}/workspace-python-app:latest"
echo ""
echo "==> Building python-app image: ${PYTHON_APP_TAG}"
sudo docker build \
    -t "${PYTHON_APP_TAG}" \
    -f "${RUNTIMES_DIR}/python-app/Dockerfile" \
    "${RUNTIMES_DIR}/python-app"
sudo docker push "${PYTHON_APP_TAG}"

# 3) node-app -----------------------------------------------------------------
NODE_APP_TAG="${REGISTRY}/workspace-node-app:latest"
echo ""
echo "==> Building node-app image: ${NODE_APP_TAG}"
sudo docker build \
    -t "${NODE_APP_TAG}" \
    -f "${RUNTIMES_DIR}/node-app/Dockerfile" \
    "${RUNTIMES_DIR}/node-app"
sudo docker push "${NODE_APP_TAG}"

# 4) Env hygiene: no baked secret or URL in either image's config env.
# Whitelist benign vars inherited from the python/node/debian bases (GPG_KEY
# and PYTHON_SHA256 are PUBLIC fingerprints, not credentials).
echo ""
echo "==> Env hygiene check (image config must carry no secret/URL)…"
BENIGN='^(PATH|LANG|LC_ALL|DEBIAN_FRONTEND|PIP_[A-Z_]+|GPG_KEY|PYTHON_VERSION|PYTHON_SHA256|NODE_VERSION|YARN_VERSION|NPM_CONFIG_[A-Z_]+)='
for TAG in "${PYTHON_APP_TAG}" "${NODE_APP_TAG}"; do
    if sudo docker inspect "${TAG}" \
         --format '{{range .Config.Env}}{{println .}}{{end}}' \
       | grep -Ev "${BENIGN}" \
       | grep -Ei 'key|secret|token|password|https?://' ; then
        echo "FATAL: ${TAG} config env contains a secret or URL — see above." >&2
        exit 1
    fi
done
echo "    OK — no baked secret/URL in image config env."

cat <<EOF

==============================================================
  Run-from-repo app runtime images pushed.
==============================================================
  base:       ${BASE_TAG}
  python-app: ${PYTHON_APP_TAG}
  node-app:   ${NODE_APP_TAG}

Next:
  1. Register the Container definitions (idempotent; on compute1, the only
     node with kubectl):
       sudo kubectl exec -i supabase-db-0 -n catalyst -- \\
         psql -U supabase -d supabase -v ON_ERROR_STOP=1 \\
         < docker/supabase/migrations/run_from_repo_apps.sql
  2. Provision an Application workload with "Run from repo" from a
     Project page and open its subdomain.
EOF
