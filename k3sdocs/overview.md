# Catalyst k3s Migration Overview

## What Was Done

The Catalyst AI Datalake was migrated from a single-host Docker Compose deployment (14 services on 192.168.1.18) to a 4-node k3s Kubernetes cluster. This document covers the full migration performed on 2026-04-16.

## Cluster Architecture

| Node | Hostname | IP | Role | Hardware |
|------|----------|----|------|----------|
| compute1 | compute1.atom.splittingatom.io | 192.168.1.80 | Server (control plane) | i7-6700T, 16GB RAM, 115GB disk |
| compute2 | compute2.atom.splittingatom.io | 192.168.1.81 | Agent | i7-6700T, 16GB RAM, 115GB disk |
| compute3 | compute3.atom.splittingatom.io | 192.168.1.82 | Agent | i7-6700T, 16GB RAM, 115GB disk |
| compute4 | compute4.atom.splittingatom.io | 192.168.1.83 | Agent | i7-6700T, 16GB RAM, 115GB disk |
| compute5 | compute5.atom.splittingatom.io | 192.168.1.84 | Agent (Docker, build host until 2026-12-31) | 12 CPU, 16GB RAM, 455GB disk (added 2026-11-25) |
| compute6 | compute6.atom.splittingatom.io | 192.168.1.85 | Agent | 12 CPU, 16GB RAM, 466GB disk (added 2026-11-25) |
| compute7 | compute7.atom.splittingatom.io | 192.168.1.86 | Agent, image build host (Docker) | 12 CPU, 16GB RAM, 466GB disk (added 2026-11-25) |

**k3s Version:** v1.35.12+k3s1
**OS:** Ubuntu 24.04 LTS
**Container Runtime:** containerd 2.2.2

## Pre-existing Cluster Components

These were already installed before the Catalyst migration:

- **Longhorn** — Distributed block storage (default StorageClass)
- **Traefik** — Ingress controller (one pod; load-balancer pods on all 7 nodes, service address 192.168.1.80, ports 80/443)
- **cert-manager** — TLS certificate management with Let's Encrypt
- **Rancher** — Cluster management UI at `rancher.atom.splittingatom.io`
- **Wildcard TLS Certificate** — `*.atom.splittingatom.io` via Let's Encrypt (ClusterIssuer: `letsencrypt-prod`)

## Migration Scope

### What Was Containerized (New)
- **Python API** (FastAPI) — previously ran directly on the host
- **Next.js UI** — previously ran directly on the host

### What Was Migrated from Docker Compose
- PostgreSQL (Iceberg catalog DB)
- PostgreSQL (Supabase app DB)
- Valkey (Redis-compatible cache)
- Supabase GoTrue (authentication)
- Rust Arrow Flight server
- Shield (data policy engine)
- Scheduler worker
- Terminal (ttyd + Claude CLI)
- Prometheus, Alertmanager, Node Exporter
- PostgreSQL exporters (catalog + app)

### What Stayed External
- **MinIO** at 192.168.1.5 — S3-compatible object storage for Parquet data files
- **Grafana** — metrics visualization (points to in-cluster Prometheus via NodePort 30090)

## Endpoints

| Service | URL | Notes |
|---------|-----|-------|
| UI | https://catalyst.atom.splittingatom.io | Next.js frontend |
| API | https://catalyst-api.atom.splittingatom.io | FastAPI + Swagger at /docs |
| Flight HTTP | https://catalyst-flight.atom.splittingatom.io | Rust data plane |
| Prometheus | http://192.168.1.80:30090 | NodePort for external Grafana |

## Accounts

| Account | Email | Role |
|---------|-------|------|
| Admin | admin@splittingatom.com | super_admin |
| Test | claude@splittingatom.com | user |

Passwords are not in the repo, which is public.

## Key Decisions

1. **Single namespace (`catalyst`)** — all services are tightly coupled and share secrets/service discovery
2. **Longhorn storage** with 2 replicas for databases, 1 replica for rebuildable data
3. **In-cluster container registry** (NodePort 30500) for custom images
4. **Prometheus in-cluster**, Grafana external — Prometheus exposed via NodePort 30090
5. **No separate ingress for Supabase Auth** — the UI Supabase client already proxies auth through the Python API
6. **Standalone Next.js output** — NEXT_PUBLIC_* env vars baked at build time
7. **API image shared** by both the API deployment and the scheduler-worker (different entrypoint command)
