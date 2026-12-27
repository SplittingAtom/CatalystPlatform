# Shared observability runbook

Cluster access for the atom cluster is by SSH to the control plane; `helm` there needs
`--kubeconfig /etc/rancher/k3s/k3s.yaml`. Every change below is a `helm upgrade` preceded by
`--dry-run`, and is undone with `helm rollback kube-prometheus-stack -n monitoring`.

## Query Prometheus as an operator

Pods outside the stack's namespace cannot reach Prometheus unless their namespace carries the
reader label. The policy does not stop traffic that originates on a node, so the API server's
service proxy (`kubectl get --raw .../services/prometheus:9090/proxy/...`) still works, as
does any hostNetwork pod. Use Grafana, or:

```bash
kubectl -n monitoring port-forward svc/prometheus 19090:9090 &
curl -s localhost:19090/api/v1/targets | head
```

## Add a product

1. Label its namespace: `kubectl label namespace <ns> splittingatom.io/monitoring=true`.
   If the product itself queries Prometheus, also `splittingatom.io/metrics-reader=true`.
2. Add `<ns>` to `kube-prometheus-stack.grafana.sidecar.dashboards.searchNamespace` in the
   cluster's values file and upgrade.
3. Turn on the product's own monitoring values and upgrade the product.
4. Check: Prometheus > Status > Targets shows the product's jobs up; its dashboard is in
   Grafana under its folder.

Never label a sandbox, team or workspace namespace.

## Rotate the Grafana admin password

```bash
kubectl -n monitoring create secret generic grafana-admin \
  --from-literal=admin-user=admin --from-literal=admin-password="$(openssl rand -hex 24)" \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n monitoring rollout restart deployment kube-prometheus-stack-grafana
```

Grafana stores the admin password in its database on first start. With no persistent volume
(the default here) a restart re-reads the Secret. If a volume is ever added, reset with
`grafana cli admin reset-admin-password` inside the pod instead.

## Resize the Prometheus volume

The StatefulSet belongs to the operator and its volume claim template cannot be edited in
place.

1. Raise `prometheus.prometheusSpec.storageSpec.volumeClaimTemplate.spec.resources.requests.storage`
   and, if set, `retentionSize` (keep it about 10% under the volume) in the values file.
2. Expand the claim directly (Longhorn expands online):
   `kubectl -n monitoring patch pvc <claim> -p '{"spec":{"resources":{"requests":{"storage":"50Gi"}}}}'`
3. Delete the StatefulSet without its pod, so the operator recreates it with the new template:
   `kubectl -n monitoring delete statefulset prometheus-kube-prometheus-stack-prometheus --cascade=orphan`
4. `helm upgrade` with the new values. Confirm `df -h /prometheus` in the pod.

## Prometheus is out of memory

Symptoms: the pod restarts with `OOMKilled`, or `PrometheusNotIngestingSamples`.

1. Find what grew: Prometheus > Status > TSDB Status, "top 10 series count by metric name"
   and "by label value pairs".
2. A product label with unbounded values (ids, paths) is the usual cause. Fix it in the
   product, or drop it with `metricRelabelings` on that product's monitor.
3. Only then raise `prometheus.prometheusSpec.resources.limits.memory`. As a rule of thumb
   allow 8 to 10 KiB per head series plus query headroom.

Catalyst's own Prometheus was raised from 1Gi to 4Gi when kube-state-metrics and cAdvisor
were added on a 4-node cluster.

## Upgrade the upstream chart

1. Read the upstream "Upgrading Chart" notes for every major version crossed.
2. Bump `version` in `Chart.yaml`, run `helm dependency update`, commit `Chart.lock`.
3. Apply the CRDs for the new version first; Helm does not upgrade CRDs:
   `helm show crds prometheus-community/kube-prometheus-stack --version <v> | kubectl apply --server-side -f -`
4. Dry-run the upgrade and read the diff against `helm get manifest`. Run
   `tests/render_test.sh`.
5. Upgrade. Check targets, rules and dashboards.

## Uninstall

`helm uninstall` leaves the CRDs and the Prometheus volume in place. Products keep running;
their monitors and rules stay as inert objects. Remove CRDs and the claim by hand only when
the stack is not coming back.

## Resizing the Prometheus volume

Do not rely on expanding the volume in place on this cluster. On 2026-12-27 an expansion from
10Gi to 50Gi never completed: Longhorn (v1.8.1) grew the replicas, then failed to rescan the
iSCSI device (`nsenter: cannot open /host/proc/<pid>/ns/mnt` in the node's `instance-manager`
log). While an expansion is pending the volume stays attached to its node, so neither scaling
Prometheus to zero nor moving the pod to another node clears it. Keep `retentionSize` below
the real filesystem size until the PersistentVolumeClaim reports the new capacity.

If the expansion sticks and the history can be lost: set the Prometheus object's `replicas` to
0, delete the PersistentVolumeClaim, set `replicas` back to 1. The operator creates a new claim
at the size in the values file. Deleting the claim deletes the metrics; get the owner's
agreement first.
