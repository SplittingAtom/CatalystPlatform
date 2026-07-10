# Files Created and Modified

Complete list of all files created or modified during the k3s migration.

## New Files Created

### Kubernetes Manifests (k8s/)

| File | Purpose |
|------|---------|
| `k8s/namespace.yaml` | Catalyst namespace definition |
| `k8s/Makefile` | Build and deploy automation (179 lines) |
| `k8s/registry/deployment.yaml` | In-cluster container registry |
| `k8s/registry/service.yaml` | Registry NodePort service (30500) |
| `k8s/registry/pvc.yaml` | Registry Longhorn PVC (10Gi) |
| `k8s/secrets/catalyst-secrets.yaml.template` | Secret template (not committed with real values) |
| `k8s/secrets/README.md` | Secret setup instructions |
| `k8s/configmaps/prometheus-config.yaml` | Prometheus scrape config + alert rules (k8s targets) |
| `k8s/configmaps/alertmanager-config.yaml` | Alertmanager routing config |
| `k8s/data/postgres.yaml` | Iceberg catalog DB StatefulSet + Service |
| `k8s/data/valkey.yaml` | Valkey cache StatefulSet + Service |
| `k8s/data/flight-rust.yaml` | Rust Flight Deployment + Service |
| `k8s/system/supabase-db.yaml` | App DB StatefulSet + Service |
| `k8s/system/supabase-auth.yaml` | GoTrue auth Deployment + Service |
| `k8s/system/api.yaml` | Python API Deployment + Service |
| `k8s/system/scheduler-worker.yaml` | Scheduler worker Deployment |
| `k8s/system/shield.yaml` | Data policy engine Deployment + Service |
| `k8s/system/terminal.yaml` | Terminal Deployment + Service |
| `k8s/frontend/ui.yaml` | Next.js UI Deployment + Service |
| `k8s/observability/prometheus.yaml` | Prometheus StatefulSet + Service + RBAC |
| `k8s/observability/alertmanager.yaml` | Alertmanager Deployment + Service + PVC |
| `k8s/observability/node-exporter.yaml` | Node Exporter DaemonSet |
| `k8s/observability/postgres-exporters.yaml` | Two postgres exporter Deployments + Services |
| `k8s/ingress/catalyst-ingress.yaml` | Traefik Ingress (3 host rules + TLS) |

### Dockerfiles and Build Files

| File | Purpose |
|------|---------|
| `Dockerfile` | Python API image (also used by scheduler-worker) |
| `.dockerignore` | Build context exclusions for API |
| `ui/Dockerfile` | Next.js standalone UI image |
| `ui/.dockerignore` | Build context exclusions for UI |

### Documentation (k3sdocs/)

| File | Purpose |
|------|---------|
| `k3sdocs/overview.md` | Migration overview and key decisions |
| `k3sdocs/architecture.md` | Service topology, resources, networking |
| `k3sdocs/deployment-guide.md` | Step-by-step deployment instructions |
| `k3sdocs/dockerfiles.md` | Dockerfile details and build args |
| `k3sdocs/troubleshooting.md` | Issues encountered and solutions |
| `k3sdocs/operations.md` | Day-to-day operations runbook |
| `k3sdocs/environment-variables.md` | Env var mapping from Docker Compose to k8s |
| `k3sdocs/files-changed.md` | This file |

## Modified Files

| File | Change |
|------|--------|
| `ui/next.config.ts` | Added `output: "standalone"` for Docker builds |
| `ui/src/app/layout.tsx` | Added `export const dynamic = "force-dynamic"` to prevent prerendering |
| `shield/Dockerfile` | Updated Go from `1.22-alpine` to `1.24-alpine` |
| `CLAUDE.md` | Added k3s cluster accounts section |

## Files NOT Modified

The following existing files were used as-is during the migration:
- `rust-flight/Dockerfile` — Rust Flight server image
- `docker/terminal/Dockerfile` — Terminal container image
- `docker/postgres/init/*.sql` — Iceberg catalog init scripts (mounted as ConfigMap)
- `docker/supabase/init/*.sql` — App DB init scripts (mounted as ConfigMap)
- `docker/prometheus/prometheus.yml` — Original kept; k8s version created in ConfigMap
- `docker/alertmanager/alertmanager.yml` — Original kept; k8s version created in ConfigMap
- `requirements.txt` — Not modified (extra deps added in Dockerfile)
- All `docker-compose*.yml` files — Kept for backward compatibility

## Cluster Node Configuration

These files were created on the k3s nodes (not in the repo):

| File | Nodes | Purpose |
|------|-------|---------|
| `/etc/rancher/k3s/registries.yaml` | All 4 nodes | Registry trust for localhost:30500 |
