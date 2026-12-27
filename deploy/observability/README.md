# Shared observability chart

One monitoring stack for the cluster: Prometheus Operator, Prometheus, Alertmanager, Grafana,
kube-state-metrics and node-exporter, from the upstream `kube-prometheus-stack` chart (pinned
in `Chart.yaml`), plus a stable read address and a network policy for Prometheus.

**This chart belongs to no product.** It is a separate chart and a separate Helm release from
`deploy/catalyst/`. Neither chart depends on the other or reads the other's values. Products
join through the contract in [CONTRACT.md](CONTRACT.md); nobody edits this chart to add a
product.

Spec: "Shared observability" (Hadron spec `3c51fc24`, project `catalyst`).

## Files

| File | What |
|---|---|
| `Chart.yaml`, `Chart.lock` | The pinned upstream dependency. |
| `values.yaml` | Defaults for a clean k3s cluster, with the contract switched on. |
| `values-atom.yaml` | The atom cluster. Read its header: it records which contract defaults are still held off. |
| `templates/` | The `prometheus` alias Service and the `prometheus-readers` NetworkPolicy. |

## Install on a clean cluster

```bash
kubectl create namespace monitoring
kubectl label namespace monitoring splittingatom.io/monitoring=true
kubectl -n monitoring create secret generic grafana-admin \
  --from-literal=admin-user=admin --from-literal=admin-password="$(openssl rand -hex 24)"
helm dependency build deploy/observability
helm upgrade --install kube-prometheus-stack deploy/observability -n monitoring -f deploy/observability/values.yaml
```

The release name is `kube-prometheus-stack` so that object names match what the upstream chart
produces on its own.

## The atom cluster

The release already exists there (installed 2026-11-30 from the upstream chart directly).
Upgrading it with this chart adopts it:

```bash
helm dependency build deploy/observability
helm upgrade kube-prometheus-stack deploy/observability -n monitoring \
  -f deploy/observability/values.yaml -f deploy/observability/values-atom.yaml --dry-run
```

At the adoption stage the dry run differs from the live release in one object only: the new
`prometheus` Service. Check that before dropping `--dry-run`.

## Rules

- No secrets in any values file. Grafana's admin account is an existing Secret.
- Do not add a product's scrape targets, rules, dashboards or metric names here.
- Upgrading the upstream chart version is its own change: bump `Chart.yaml`, rebuild
  `Chart.lock`, apply the CRDs for that version first (Helm does not upgrade CRDs), then
  dry-run.
