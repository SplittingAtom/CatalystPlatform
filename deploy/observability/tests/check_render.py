"""Assertions over `helm template` output of the shared observability chart.

argv: default.yaml atom.yaml values-atom.yaml
The default render must carry the whole product contract (CONTRACT.md). The atom
render may hold a contract default off only if values-atom.yaml says so in its
header, so that a hold-off cannot be forgotten silently.
"""
import sys

import yaml

MON = {"matchLabels": {"splittingatom.io/monitoring": "true"}}
READER = {"splittingatom.io/metrics-reader": "true"}
failures = []


def check(ok, msg):
    if not ok:
        failures.append(msg)


def load(path):
    out = {}
    for doc in yaml.safe_load_all(open(path)):
        if doc:
            out[(doc["kind"], doc["metadata"]["name"])] = doc
    return out


def one(objs, kind):
    found = [o for (k, _), o in objs.items() if k == kind]
    return found[0] if len(found) == 1 else None


default, atom = load(sys.argv[1]), load(sys.argv[2])
atom_values_text = open(sys.argv[3]).read()

# --- default render: the full contract ---------------------------------------
prom = one(default, "Prometheus")
check(prom is not None, "default: exactly one Prometheus")
if prom:
    spec = prom["spec"]
    for sel in ("serviceMonitor", "podMonitor", "rule", "probe"):
        check(spec.get(f"{sel}NamespaceSelector") == MON, f"default: {sel}NamespaceSelector must be the monitoring label")
        check(spec.get(f"{sel}Selector") == {}, f"default: {sel}Selector must be empty (no release label needed)")

am = one(default, "Alertmanager")
check(am is not None, "default: Alertmanager enabled")
if am:
    check(am["spec"].get("alertmanagerConfigNamespaceSelector") == MON, "default: AlertmanagerConfig namespace selector")
    strategy = (am["spec"].get("alertmanagerConfigMatcherStrategy") or {}).get("type", "OnNamespace")
    check(strategy == "OnNamespace", "default: AlertmanagerConfig routes must be scoped to their namespace")

np = default.get(("NetworkPolicy", "prometheus-readers"))
check(np is not None, "default: prometheus-readers NetworkPolicy present")
if np:
    spec = np["spec"]
    check(spec["podSelector"] == {"matchLabels": {"app.kubernetes.io/name": "prometheus"}}, "policy selects the Prometheus pods")
    check(spec["policyTypes"] == ["Ingress"], "policy is ingress-only")
    peers = [p for rule in spec["ingress"] for p in rule.get("from", [])]
    check({"podSelector": {}} in peers, "policy admits the stack's own namespace")
    ns_peers = [p for p in peers if "namespaceSelector" in p]
    check(ns_peers == [{"namespaceSelector": {"matchLabels": READER}}], "policy admits only reader-labelled namespaces from outside")
    check(not any("ipBlock" in p for p in peers), "policy has no ipBlock peer")

svc = default.get(("Service", "prometheus"))
check(svc is not None, "default: prometheus alias Service present")
if svc:
    check(svc["spec"]["type"] == "ClusterIP", "alias Service is ClusterIP")
    check(svc["spec"]["ports"][0]["port"] == 9090, "alias Service on 9090")

for render_name, objs in (("default", default), ("atom", atom)):
    for (kind, name), obj in objs.items():
        if kind == "Service":
            check(obj["spec"].get("type", "ClusterIP") == "ClusterIP", f"{render_name}: Service {name} must not be NodePort/LoadBalancer")
        if kind == "Ingress":
            check(name.endswith("-grafana"), f"{render_name}: only Grafana may have an ingress, found {name}")
        if kind == "Secret":
            for key in (obj.get("data") or {}):
                check("password" not in key.lower(), f"{render_name}: Secret {name} carries a password; use an existing Secret")
    graf = [o for (k, n), o in objs.items() if k == "Deployment" and n.endswith("-grafana")]
    check(len(graf) == 1, f"{render_name}: one Grafana Deployment")
    for dep in graf:
        env = {e["name"]: e for c in dep["spec"]["template"]["spec"]["containers"] for e in c.get("env", [])}
        check("valueFrom" in env.get("GF_SECURITY_ADMIN_PASSWORD", {}), f"{render_name}: Grafana admin password from a Secret")
    ini = [o for (k, n), o in objs.items() if k == "ConfigMap" and n.endswith("-grafana")]
    for cm in ini:
        text = cm["data"].get("grafana.ini", "")
        anon_off = "[auth.anonymous]\nenabled = false" in text
        if render_name == "default":
            check(anon_off, "default: anonymous access off")
        elif not anon_off:
            # A cluster may open Grafana to anonymous viewers only as a declared,
            # dated exception, and never above Viewer.
            check("ANONYMOUS VIEWER ACCESS" in atom_values_text, "atom: anonymous access is on but not declared in the values header")
            check("org_role = Viewer" in text, "atom: anonymous access must be Viewer")
        check("allow_sign_up = false" in text, f"{render_name}: sign-up off")

# --- atom render: the contract must stay on ----------------------------------
aam = one(atom, "Alertmanager")
check(aam is not None, "atom: Alertmanager must stay on (CAT-341)")
if aam:
    check(aam["spec"].get("alertmanagerConfigNamespaceSelector") == MON, "atom: AlertmanagerConfig namespace selector")

aprom = one(atom, "Prometheus")
if aprom and aprom["spec"].get("serviceMonitorNamespaceSelector") != MON:
    check(False, "atom: namespace selection must stay on (CAT-339)")
check(("NetworkPolicy", "prometheus-readers") in atom, "atom: the reader policy must stay on (CAT-340)")

for name in ("password:", "token:", "apiKey:", "secretKey:"):
    check(name not in atom_values_text, f"values-atom.yaml must not contain '{name}'")

if failures:
    print(f"{len(failures)} check(s) failed:")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print(f"render checks passed ({len(default)} default objects, {len(atom)} atom objects)")
