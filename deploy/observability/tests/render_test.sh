#!/usr/bin/env bash
# Render tests for the shared observability chart (spec R-OPS-5).
# Needs helm and python3 with PyYAML. Touches no cluster.
#   deploy/observability/tests/render_test.sh
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
out="$(mktemp -d)"; trap 'rm -rf "$out"' EXIT
HELM="${HELM:-helm}"
[ -n "$(ls "$here"/charts/*.tgz 2>/dev/null)" ] || $HELM dependency build "$here" >/dev/null
$HELM lint "$here" >/dev/null
$HELM template kube-prometheus-stack "$here" -n monitoring > "$out/default.yaml"
$HELM template kube-prometheus-stack "$here" -n monitoring -f "$here/values-atom.yaml" > "$out/atom.yaml"
python3 "$here/tests/check_render.py" "$out/default.yaml" "$out/atom.yaml" "$here/values-atom.yaml"
