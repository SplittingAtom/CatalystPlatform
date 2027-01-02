#!/usr/bin/env bash
# Render and rule tests for Catalyst's side of the shared monitoring stack.
# Needs docker and python3 with PyYAML. Touches no cluster.
#   deploy/catalyst/tests/shared_monitoring_test.sh
set -euo pipefail
chart="$(cd "$(dirname "$0")/.." && pwd)"
out="$(mktemp -d)"; trap 'rm -rf "$out"' EXIT
chmod 755 "$out"
render() { docker run --rm -v "$chart:/chart:ro" alpine/helm:3.20.2 template catalyst /chart -n catalyst \
  --set models.provider.existingSecret=x,observability.grafana.existingSecret=x "$@"; }
render > "$out/off.yaml"
render --set observability.shared.enabled=true > "$out/on.yaml"
python3 - "$out" "$chart" <<'PY'
import sys, yaml
out, chart = sys.argv[1:]
load = lambda n: [d for d in yaml.safe_load_all(open(f"{out}/{n}.yaml")) if d]
crds = lambda docs: [d for d in docs if d["apiVersion"].startswith("monitoring.coreos.com/")]
assert not crds(load("off")), "monitoring objects rendered with the shared stack off"
objs = crds(load("on"))
monitors = {d["metadata"]["name"]: d for d in objs if d["kind"] == "PodMonitor"}
assert len(monitors) == 10, sorted(monitors)
assert monitors["catalyst-mlserver"]["spec"]["namespaceSelector"] == {"any": True}
assert all("namespaceSelector" not in m["spec"] for n, m in monitors.items() if n != "catalyst-mlserver")
[rule] = [d for d in objs if d["kind"] == "PrometheusRule"]
groups = rule["spec"]["groups"]
want = yaml.safe_load(open(f"{chart}/values.yaml"))["observability"]["shared"]["ruleGroups"]
assert sorted(g["name"] for g in groups) == sorted(want), "a name in ruleGroups matches no group"
for g in groups:
    for r in g["rules"]:
        assert r["labels"]["namespace"] == "catalyst" and r["labels"]["severity"], r["alert"]
yaml.safe_dump({"groups": groups}, open(f"{out}/full.yaml", "w"))
# promtool compares annotations as well; the tests are about firing and labels.
for g in groups:
    for r in g["rules"]: r.pop("annotations", None)
yaml.safe_dump({"groups": groups}, open(f"{out}/rules.yaml", "w"))
print(f"render ok: {len(monitors)} monitors, {sum(len(g['rules']) for g in groups)} rules")
PY
cp "$chart/tests/shared_rules_test.yaml" "$chart/observability/alerts.yml" "$out/"; chmod -R a+rX "$out"
docker run --rm -v "$out:/t:ro" -w /t --entrypoint promtool prom/prometheus:v3.16.0 check rules full.yaml alerts.yml
docker run --rm -v "$out:/t:ro" -w /t --entrypoint promtool prom/prometheus:v3.16.0 test rules shared_rules_test.yaml
