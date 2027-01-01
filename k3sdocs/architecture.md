# k3s Architecture

## Service Topology

```
                        ┌──────────────────────────────────────────────────────────┐
                        │                    INGRESS (Traefik)                      │
                        │         *.atom.splittingatom.io (wildcard TLS)           │
                        └────────┬──────────────────┬──────────────────┬───────────┘
                                 │                  │                  │
                   catalyst.atom.│  catalyst-api.atom│  catalyst-flight.atom
                                 │                  │                  │
                        ┌────────▼──┐      ┌────────▼──┐      ┌───────▼────┐
                        │  UI :3000 │      │ API :8000 │      │ Flight     │
                        │ (Next.js) │      │ (FastAPI) │      │ Rust :8817 │
                        └───────────┘      └─────┬─────┘      └──────┬─────┘
                                                 │                   │
                    ┌────────────────────────────┼───────────────────┤
                    │              │              │                   │
              ┌─────▼─────┐ ┌─────▼────┐  ┌─────▼─────┐   ┌────────▼──────┐
              │ Supabase  │ │  Shield  │  │  Valkey   │   │ Iceberg REST  │
              │ Auth :9999│ │   :8818  │  │   :6379   │   │ Catalog API   │
              └─────┬─────┘ └─────┬────┘  └───────────┘   │ (via API)     │
                    │             │                         └───────────────┘
              ┌─────▼─────────────▼──────┐     ┌──────────────────┐
              │   Supabase DB (App)      │     │  Postgres        │
              │   PostgreSQL 15 :5432    │     │  (Iceberg Cat.)  │
              │   10Gi Longhorn PVC      │     │  PG 16 :5432     │
              └──────────────────────────┘     │  5Gi Longhorn    │
                                               └──────────────────┘
```

## Service Inventory (19 pods)

| Service | Kind | Replicas | Image | Ports | Node |
|---------|------|----------|-------|-------|------|
| api | Deployment | 1 | catalyst/api:latest | 8000 | compute4 |
| ui | Deployment | 1 | catalyst/ui:latest | 3000 | compute1 |
| flight-rust | Deployment | 3–6 (HPA, CPU 70%) | catalyst/flight-rust@sha256 (digest-pinned) | 8816, 8817 | spread across nodes, prefers compute5–7 |
| postgres | StatefulSet | 1 | postgres:16-alpine | 5432 | compute4 |
| supabase-db | StatefulSet | 1 | postgres:15-alpine | 5432 | compute3 |
| valkey | StatefulSet | 1 | valkey/valkey:7.2-alpine | 6379 | compute3 |
| supabase-auth | Deployment | 1 | supabase/gotrue:v2.143.0 | 9999 | compute2 |
| shield | Deployment | 1 | catalyst/shield:latest | 8818 | compute2 |
| scheduler-worker | Deployment | 1 | catalyst/api:latest | (none) | compute3 |
| terminal | Deployment | 1 | catalyst/terminal:latest | 7681 | compute2 |
| prometheus | StatefulSet | 1 | prom/prometheus:v2.48.0 | 9090 | compute1 |
| alertmanager | Deployment | 1 | prom/alertmanager:v0.26.0 | 9093 | compute3 |
| node-exporter | DaemonSet | 4 | prom/node-exporter:v1.7.0 | 9100 | all nodes |
| postgres-exporter-catalog | Deployment | 1 | postgres-exporter:v0.15.0 | 9187 | compute4 |
| postgres-exporter-app | Deployment | 1 | postgres-exporter:v0.15.0 | 9188 | compute2 |
| registry | Deployment | 1 | registry:2 | 5000 (NodePort 30500) | compute3 |

## Persistent Volumes

| PVC | Size | Longhorn Replicas | Purpose |
|-----|------|-------------------|---------|
| data-postgres-0 | 5Gi | 2 | Iceberg catalog metadata |
| data-supabase-db-0 | 10Gi | 2 | Application data (auth, config, gists, etc.) |
| data-valkey-0 | 2Gi | 2 | Rate limiting, sessions, cache (AOF + RDB) |
| data-prometheus-0 | 15Gi | 1 | Metrics time-series (15d retention, rebuildable) |
| alertmanager-data | 1Gi | 1 | Alert state (transient) |
| registry-data | 40Gi | 3 | Container image layers (repushable) |

**Total:** 43Gi raw, ~60Gi with Longhorn replication.

## Resource Allocation

| Pod | Request (mem/cpu) | Limit (mem/cpu) |
|-----|-------------------|-----------------|
| api | 2Gi / 500m | 6Gi / 2000m |
| flight-rust | 1Gi / 1000m (×3–6 replicas) | 4Gi / 2000m |
| postgres | 256Mi / 250m | 1Gi / 1000m |
| supabase-db | 256Mi / 250m | 1Gi / 1000m |
| valkey | 128Mi / 100m | 384Mi / 500m |
| supabase-auth | 128Mi / 100m | 256Mi / 500m |
| shield | 64Mi / 100m | 256Mi / 500m |
| scheduler-worker | 128Mi / 100m | 512Mi / 500m |
| terminal | 256Mi / 250m | 1Gi / 1000m |
| ui | 128Mi / 100m | 512Mi / 500m |
| prometheus | 256Mi / 250m | 1Gi / 1000m |
| alertmanager | 64Mi / 50m | 128Mi / 250m |
| node-exporter (x4) | 32Mi / 50m | 64Mi / 100m |
| pg-exporters (x2) | 32Mi / 50m | 64Mi / 100m |
| registry | 64Mi / 50m | 256Mi / 250m |

**Total requests:** ~4.2Gi RAM, ~2.4 CPU cores across the cluster (64GB / 32 threads available).

## Networking

### Internal DNS (within `catalyst` namespace)

Services are reachable by short name within the namespace:
- `postgres:5432` — Iceberg catalog DB
- `supabase-db:5432` — App DB
- `valkey:6379` — Cache
- `api:8000` — Python API
- `flight-rust:8816` (gRPC) / `flight-rust:8817` (HTTP) — ClusterIP balances per TCP connection; in-cluster clients must not hold keep-alive pools (catalyst-mcp disables keep-alives for this upstream) or traffic pins to one replica. External traffic via Traefik is balanced per request.
- `supabase-auth:9999` — GoTrue auth
- `shield:8818` — Data policy engine

### External Access

| Method | Target | Port |
|--------|--------|------|
| Traefik Ingress | UI, API, Flight HTTP | 443 (HTTPS) |
| NodePort | Prometheus | 30090 |
| NodePort | Container Registry | 30500 |

### External Service Dependencies

| Service | Address | Purpose |
|---------|---------|---------|
| MinIO | 192.168.1.5:9000 | S3 object storage for Parquet files |
| Grafana | External | Points to Prometheus at 192.168.1.80:30090 |

## Secrets

All secrets are stored in two Kubernetes Secrets in the `catalyst` namespace:

### `catalyst-secrets` (Opaque)
| Key | Used By |
|-----|---------|
| POSTGRES_PASSWORD | postgres, postgres-exporter-catalog, api |
| SUPABASE_DB_PASSWORD | supabase-db, supabase-auth, shield, api, scheduler-worker, postgres-exporter-app |
| SUPABASE_JWT_SECRET | supabase-auth, api, flight-rust |
| SUPABASE_ANON_KEY | api |
| SUPABASE_SERVICE_KEY | api |
| S3_ACCESS_KEY | api |
| S3_SECRET_KEY | api |
| GRAFANA_PASSWORD | (external Grafana) |

### `catalyst-file-secrets` (Opaque)
| Key | Used By |
|-----|---------|
| anthropic-api-key | terminal (mounted as file at /home/catalyst/.secrets/anthropic_api_key) |

### `wildcard-atom-tls` (kubernetes.io/tls)
Copied from `kube-system` namespace. Contains the Let's Encrypt wildcard cert for `*.atom.splittingatom.io`.
