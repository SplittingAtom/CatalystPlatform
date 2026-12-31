#!/bin/bash
# Build + push the AutoML Studio runtime image to the Forgejo OCI registry.
#
# Backs the builtin 'automl-studio' Container (supported_types: application).
# Multi-stage build: the React frontend is built in a node stage and served
# by the FastAPI backend, so the image needs no build args.
#
# Run on the build host, compute7, after rsync'ing the source there (it has
# the large root disk; do not build on compute1, the control plane):
#   ssh claude@compute7.atom.splittingatom.io
#   cd ~/catalyst-src
#   ./scripts/build-automl-studio.sh
#
# Idempotent — safe to re-run.
set -euo pipefail

SRC_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REGISTRY="${COMPUTE_IMAGE_REGISTRY:-git.atom.splittingatom.io/catalyst-containers}"
TAG="${REGISTRY}/workspace-automl-studio:latest"

echo "==> Building AutoML Studio image: ${TAG}"
sudo docker build \
    -t "${TAG}" \
    -f "${SRC_ROOT}/apps/automl-studio/Dockerfile" \
    "${SRC_ROOT}/apps/automl-studio"
sudo docker push "${TAG}"
echo "==> Done."
