#!/bin/bash
# Deploy the Compute (Workspaces) module to the k3s cluster.
#
# Runs in three phases on two hosts, because images are built on compute5 (the
# build host, large root disk) and kubectl only works on compute1 (the control
# plane; agents have no kubeconfig). rsync the source to BOTH hosts first.
# Every phase is idempotent — safe to re-run.
#
# Prereqs (already true for existing Catalyst deployments):
#   * catalyst namespace exists
#   * supabase-db pod is running
#   * in-cluster registry running at localhost:30500
#   * wildcard-atom-tls secret exists in `catalyst` namespace
#
# Steps:
#   1. Apply 18-compute-schema.sql to the existing Supabase DB
#   2. Refresh the supabase-init ConfigMap so fresh installs get the schema
#   3. Apply compute RBAC (ServiceAccount + ClusterRoleBinding + builds namespace)
#   4. Build + push the 5 built-in workspace runtime images
#   5. Rebuild + push the API image (new routes + reconciler)
#   6. Rebuild + push the UI image (new Workspaces tab + Compute admin page)
#   7. Rollout-restart api and ui
#
# Usage (from the dev machine, after rsync to ~/catalyst-src on both hosts):
#   K=claude@compute1.atom.splittingatom.io   # kubectl
#   B=claude@compute5.atom.splittingatom.io   # docker
#   ssh $K 'cd ~/catalyst-src && ./scripts/deploy-compute-module.sh prep'      # steps 1-3
#   ANON_KEY=$(ssh $K "sudo kubectl get secret catalyst-secrets -n catalyst \
#     -o jsonpath='{.data.SUPABASE_ANON_KEY}' | base64 -d")
#   ssh $B "cd ~/catalyst-src && ANON_KEY='$ANON_KEY' ./scripts/deploy-compute-module.sh build"  # steps 4-6
#   ssh $K 'cd ~/catalyst-src && ./scripts/deploy-compute-module.sh rollout'   # step 7
#
# `all` runs every phase on one host that has both docker and kubectl.

set -euo pipefail

SRC_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NAMESPACE="catalyst"
KUBECTL="sudo kubectl"
# Runtime images are pulled from the Forgejo registry (catalyst-containers org)
# by the workspace pods — pushing anywhere else (e.g. the retired in-cluster
# localhost:30500 registry) silently never reaches running workloads.
# docker must be logged in: sudo docker login git.atom.splittingatom.io
REGISTRY="${RUNTIME_REGISTRY:-git.atom.splittingatom.io/catalyst-containers}"

PHASE="${1:-}"
case "$PHASE" in
  prep|build|rollout|all) ;;
  *) echo "usage: $0 prep|build|rollout|all   (prep + rollout on compute1, build on compute5)" >&2; exit 2 ;;
esac

echo "==> Using source root: ${SRC_ROOT}"
cd "$SRC_ROOT"

phase_prep() {

# -------------------------------------------------------------------------
# Sanity checks
# -------------------------------------------------------------------------

echo "==> Checking cluster access…"
${KUBECTL} get ns "${NAMESPACE}" > /dev/null

echo "==> Checking supabase-db pod…"
${KUBECTL} wait --for=condition=ready pod -l app.kubernetes.io/name=supabase-db \
  -n "${NAMESPACE}" --timeout=30s

echo "==> Checking wildcard TLS secret…"
${KUBECTL} get secret wildcard-atom-tls -n "${NAMESPACE}" > /dev/null || {
  echo "FATAL: wildcard-atom-tls not found in ${NAMESPACE} namespace."
  echo "       Run: (cd k8s && make copy-tls)"
  exit 1
}

# -------------------------------------------------------------------------
# 1. Apply the compute schema to the live DB
# -------------------------------------------------------------------------

echo ""
echo "==> Applying 18-compute-schema.sql to supabase-db (live)…"
${KUBECTL} exec -i supabase-db-0 -n "${NAMESPACE}" -- \
  psql -U supabase -d supabase -v ON_ERROR_STOP=1 \
  < "$SRC_ROOT/docker/supabase/init/18-compute-schema.sql"

# -------------------------------------------------------------------------
# 2. Refresh supabase-init ConfigMap (for fresh installs)
# -------------------------------------------------------------------------

echo ""
echo "==> Refreshing supabase-init ConfigMap…"
${KUBECTL} create configmap supabase-init \
  --namespace="${NAMESPACE}" \
  --from-file="$SRC_ROOT/docker/supabase/init/" \
  --dry-run=client -o yaml | ${KUBECTL} apply -f -

# -------------------------------------------------------------------------
# 3. Apply compute RBAC
# -------------------------------------------------------------------------

echo ""
echo "==> Applying compute RBAC + builds namespace…"
${KUBECTL} apply -f "$SRC_ROOT/k8s/system/compute-controller-rbac.yaml"

}

phase_build() {
# -------------------------------------------------------------------------
# 4. Build + push built-in workspace runtime images
# -------------------------------------------------------------------------

RUNTIMES=(jupyterlab code-server marimo langflow claude-code)

for r in "${RUNTIMES[@]}"; do
  echo ""
  echo "==> Building runtime image: workspace-${r}"
  sudo docker build \
    -t "${REGISTRY}/workspace-${r}:latest" \
    -f "$SRC_ROOT/docker/compute-runtimes/${r}/Dockerfile" \
    "$SRC_ROOT/docker/compute-runtimes/${r}"
  sudo docker push "${REGISTRY}/workspace-${r}:latest"
done

# -------------------------------------------------------------------------
# 5. Rebuild API image with the new compute routes + reconciler
# -------------------------------------------------------------------------

echo ""
echo "==> Rebuilding API image…"
sudo docker build -t "${REGISTRY}/catalyst/api:latest" -f "$SRC_ROOT/Dockerfile" "$SRC_ROOT"
sudo docker push "${REGISTRY}/catalyst/api:latest"

# -------------------------------------------------------------------------
# 6. Rebuild UI image with the new Workspaces tab + Compute admin page
# -------------------------------------------------------------------------

# The build host has no cluster access, so the anon key (baked into the UI
# bundle) comes in through the environment; `all` reads it from the cluster.
if [ -z "${ANON_KEY:-}" ]; then
  if [ "$PHASE" = all ]; then
    ANON_KEY=$(${KUBECTL} get secret catalyst-secrets -n "${NAMESPACE}" \
      -o jsonpath='{.data.SUPABASE_ANON_KEY}' | base64 -d)
  else
    echo "FATAL: set ANON_KEY (see Usage at the top of this script)." >&2
    exit 1
  fi
fi

echo ""
echo "==> Rebuilding UI image…"
sudo docker build \
  --build-arg NEXT_PUBLIC_API_URL=https://catalyst-api.atom.splittingatom.io \
  --build-arg NEXT_PUBLIC_RUST_API_URL=https://catalyst-flight.atom.splittingatom.io \
  --build-arg NEXT_PUBLIC_SUPABASE_URL=https://catalyst-api.atom.splittingatom.io \
  --build-arg NEXT_PUBLIC_SUPABASE_ANON_KEY="${ANON_KEY}" \
  -t "${REGISTRY}/catalyst/ui:latest" "$SRC_ROOT/ui"
sudo docker push "${REGISTRY}/catalyst/ui:latest"

}

phase_rollout() {
# -------------------------------------------------------------------------
# 7. Apply updated API deployment (new env vars + ServiceAccount) + rollout
# -------------------------------------------------------------------------

echo ""
echo "==> Applying updated api.yaml (serviceAccount + compute env)…"
${KUBECTL} apply -f "$SRC_ROOT/k8s/system/api.yaml"

echo "==> Rolling out api and ui…"
${KUBECTL} rollout restart deployment/api -n "${NAMESPACE}"
${KUBECTL} rollout restart deployment/ui  -n "${NAMESPACE}"

${KUBECTL} rollout status deployment/api -n "${NAMESPACE}" --timeout=120s
${KUBECTL} rollout status deployment/ui  -n "${NAMESPACE}" --timeout=120s

# -------------------------------------------------------------------------
# Done
# -------------------------------------------------------------------------

cat <<EOF

==============================================================
  Compute module deployed.
==============================================================

Next steps:

  1. Enable the feature flags. From your dev machine:

       ./scripts/enable-compute-feature.sh

     (or toggle via UI: Configurations → Feature Flags →
      'workspaces_enabled' and 'compute_admin_enabled')

  2. Grant your user 'workspaces' read + contributor access via
     User Management, or make sure the caller is super_admin.

  3. Verify the runtime images made it to the registry:

       curl -s http://localhost:30500/v2/_catalog | jq

     Expected: workspace-jupyterlab, workspace-code-server,
               workspace-marimo, workspace-langflow,
               workspace-claude-code (and catalyst/api, catalyst/ui).

  4. Tail the API logs for reconciler startup:

       sudo kubectl logs -f deployment/api -n catalyst \\
         | grep -i compute

  5. Open https://catalyst.atom.splittingatom.io → Workspaces tab
     → Launch → pick JupyterLab → wait for Ready → Open.

Troubleshooting:

  * If workspace ingress 404s: check
      sudo kubectl get ingress -A | grep ^catalyst-ws-
    and make sure the Host matches your wildcard DNS setup.

  * If HTTPS fails with cert error: confirm the provisioner copied
    wildcard-atom-tls into the workspace namespace:
      sudo kubectl get secret -n catalyst-ws-<slug> wildcard-atom-tls

EOF
}

case "$PHASE" in
  prep)    phase_prep ;;
  build)   phase_build ;;
  rollout) phase_rollout ;;
  all)     phase_prep; phase_build; phase_rollout ;;
esac
