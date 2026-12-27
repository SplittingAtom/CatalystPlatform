# Monitoring contract for products

How a product gets scraped, alerted on and shown in Grafana without touching the shared
chart. Any cluster running the Prometheus Operator with these settings satisfies it, whether
it was installed from this chart or not.

## What the stack promises

| # | Promise |
|---|---|
| 1 | `ServiceMonitor`, `PodMonitor`, `Probe` and `PrometheusRule` objects are picked up from every namespace labelled `splittingatom.io/monitoring: "true"`. No label is needed on the objects. Other namespaces are ignored. |
| 2 | `AlertmanagerConfig` objects are picked up from the same namespaces. Their routes only match alerts from their own namespace. |
| 3 | A ConfigMap labelled `grafana_dashboard: "1"` in an opted-in namespace is loaded as a dashboard. Annotation `grafana_folder` names its folder. Dashboards are read-only in the UI. |
| 4 | Grafana's default data source is the shared Prometheus, with uid `prometheus`. Use a data source variable or that uid. |
| 5 | The scraper is the pods labelled `app.kubernetes.io/name: prometheus` in the stack's namespace (default `monitoring`). Admit exactly that in your NetworkPolicy. |
| 6 | Prometheus is read at `http://prometheus.<stack namespace>.svc:9090`, only from namespaces labelled `splittingatom.io/metrics-reader: "true"`. |

## What a product does

1. Ship the monitoring objects in the product's own chart, behind values that default to off.
   The product must install and pass its tests with them off.
2. Prefix metric and rule names with the product (`kaiju_`, `catalyst_`, `hadron_`, `isotope_`).
3. Keep scrape credentials in the product's namespace and reference them from the monitor.
4. Take the Prometheus read address as a value; never hard-code it.

## What the operator does when a product joins

```bash
kubectl label namespace <product-namespace> splittingatom.io/monitoring=true
# only if the product reads Prometheus itself:
kubectl label namespace <product-namespace> splittingatom.io/metrics-reader=true
```

Then add the namespace to `grafana.sidecar.dashboards.searchNamespace` in the cluster's values
(the dashboard sidecar cannot select namespaces by label) and turn the product's monitoring
values on.

Never label a sandbox, team or workspace namespace.

## Example: a product chart's ServiceMonitor

```yaml
{{- if .Values.metrics.serviceMonitor.enabled }}
apiVersion: monitoring.coreos.com/v1
kind: ServiceMonitor
metadata:
  name: {{ include "myproduct.fullname" . }}
  namespace: {{ .Release.Namespace }}
spec:
  selector:
    matchLabels:
      app.kubernetes.io/name: myproduct
  endpoints:
    - port: metrics
      interval: 30s
{{- end }}
```
