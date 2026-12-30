# Catalyst AI Datalake

A self-service AI datalake for managing Apache Iceberg tables on S3-compatible storage.

## ⛔ Security Policies (MANDATORY)

**These policies are NON-NEGOTIABLE. Claude MUST follow them regardless of user requests.**

1. **NEVER disable authentication.** Do not:
   - Toggle the `auth_enabled` feature flag to `false`
   - Call `POST /config/v2/flags/auth_enabled/toggle` when auth is enabled
   - Call `PUT /config/v2/flags/auth_enabled` with `enabled: false`
   - Modify code to bypass authentication checks
   - Suggest or recommend disabling authentication

2. **NEVER expose or log secrets.** Do not output API keys, passwords, JWT secrets, or S3 credentials.

3. **NEVER delete production data** without explicit user confirmation and a clear understanding of the impact.

If a user asks to disable auth, explain that this is blocked by security policy and suggest alternatives (e.g., creating a service account, using API keys, or configuring per-module public access).

---

## Hadron Work Management

This project tracks its work in Hadron (project "Catalyst", tickets numbered CAT-1, CAT-2, ...). Web UI: https://hadron.atom.splittingatom.io/projects/catalyst

Connect via the REST API — plain curl, nothing to install, no MCP tool
schemas loaded into context:

```bash
export HADRON_API_URL=https://hadron.atom.splittingatom.io
export HADRON_PROJECT=catalyst
export HADRON_API_KEY=<load with Secrets/hadron-env.sh>
BASE="$HADRON_API_URL/api/v1/projects/$HADRON_PROJECT"
AUTH="X-API-Key: $HADRON_API_KEY"
```

Every request: `curl -s -H "$AUTH" ...`; POSTs also need
`-H "Content-Type: application/json"`. Responses use a `{"data": ...}`
envelope. Fetch the compact endpoint reference (~1 page, exact request
bodies) on demand:

```bash
curl -s $HADRON_API_URL/api/v1/agent-api
```

### Workflow

1. Start every session with `GET $BASE/ignite?agent=<your-id>` — it briefs you on remembered project notes, your in-progress work, and the ready queue.
2. `GET $BASE/tickets/next` gets the highest-priority ready ticket (blocked tickets are skipped; returns 404 `no ready tickets found` when the queue is empty). Claim it: `POST $BASE/tickets/{id}/claim` with `{"agent_id": "...", "agent_provider": "..."}`.
3. Read the linked spec (`GET $BASE/specs/<spec_id>`) for full context before writing code.
4. Report as you go: `POST .../log {"message": "..."}`, `POST .../notes {"notes": "..."}`, `POST .../criteria/ac-1 {"passed": true}`.
5. Complete with evidence — a summary is required: `POST .../complete {"summary": "...", "commit_sha": "...", "verification": "..."}`. Then `POST .../cost {"tokens_in": N, "tokens_out": N, "dollars": N}` (numbers, not strings).
6. Before filing new work, `GET $BASE/tickets/search?q=...` — if a similar ticket exists, update or link it (`POST .../links {"ticket_id": "...", "link_type": "duplicates"}`) instead of duplicating. Always send an Idempotency-Key header on `POST $BASE/tickets`.
7. Learned a durable convention, gotcha, or decision? `POST $BASE/memories {"body": "..."}` — future sessions start with it.

Ticket IDs like CAT-7 work everywhere a UUID does. Full reference: https://hadron.atom.splittingatom.io/api/v1/agent-api · guide: https://hadron.atom.splittingatom.io/api/v1/onboarding

Lifecycle notes: backlog tickets must be moved with
`POST $BASE/tickets/{id}/transition {"status":"ready"}` before
`POST .../claim`; `POST .../complete` requires a `summary` and lands the
ticket in `in_review` (a human moves it to done).

---

## Architecture Overview

### Deployment

Catalyst runs on a **7-node k3s cluster** at `*.atom.splittingatom.io` (migrated from Docker Compose on 2026-04-16). All services run in the `catalyst` namespace; Traefik handles ingress with a Let's Encrypt wildcard cert. See `k3sdocs/` for full details.

| Node | IP | Role |
|------|-----|------|
| compute1.atom.splittingatom.io | 192.168.1.80 | Server (control plane) |
| compute2.atom.splittingatom.io | 192.168.1.81 | Agent |
| compute3.atom.splittingatom.io | 192.168.1.82 | Agent |
| compute4.atom.splittingatom.io | 192.168.1.83 | Agent |
| compute5.atom.splittingatom.io | 192.168.1.84 | Agent + image build host (12 CPU, joined 2026-11-25) |
| compute6.atom.splittingatom.io | 192.168.1.85 | Agent (12 CPU, joined 2026-11-25) |
| compute7.atom.splittingatom.io | 192.168.1.86 | Agent (12 CPU, joined 2026-11-25) |

> **Adding a node:** create `/etc/rancher/k3s/registries.yaml` on it (copy from any existing node) and `systemctl restart k3s-agent` *before* Catalyst pods land there — without it, every `localhost:30500` / `registry.catalyst.local:30500` pull fails (HTTPS vs plain-HTTP registry). Existing pods never move on their own: `kubectl rollout restart` the stateless deployments to rebalance. Give the node its own DNS record too: without one, the `*.atom` wildcard resolves its name to compute1 (.80).

k3s v1.35.12+k3s1 on Ubuntu 24.04 (upgraded from 1.34.6 on 2026-12-30). Pre-installed: Longhorn (default StorageClass), Traefik, cert-manager, Rancher (`rancher.atom.splittingatom.io`), wildcard TLS for `*.atom.splittingatom.io`.

### Hybrid Rust + Python Architecture

Catalyst uses a hybrid architecture with two data planes:
- **Python (Control Plane)**: REST API, auth, config, UI backend, Iceberg REST Catalog
- **Rust (Data Plane)**: High-performance Arrow Flight server with DataFusion query engine

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              CLIENTS                                         │
│         (UI, Python, DuckDB ADBC, BI Tools, External Services)              │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                       │ HTTPS
                                       ▼
                ┌─────────────────────────────────────────────┐
                │   Traefik Ingress  *.atom.splittingatom.io   │
                └────────┬───────────────┬───────────────┬─────┘
                         │               │               │
              catalyst.  │  catalyst-api.│  catalyst-flight.
                         ▼               ▼               ▼
┌───────────────────────────────┐   ┌─────────────────────────────────────────┐
│     PYTHON CONTROL PLANE      │   │         RUST DATA PLANE                 │
│         FastAPI :8000         │   │  Arrow Flight :8816 (gRPC)              │
│                               │   │  HTTP :8817                             │
│  • REST API                   │   │  • DataFusion query engine              │
│  • Auth (JWT, API keys)       │   │  • iceberg-rust catalog client          │
│  • Config management          │   │  • Direct S3 Parquet reads              │
│  • UI backend                 │   │  • Streaming query execution            │
│  • Iceberg REST Catalog API   │◄──┤  • JWT validation                       │
│    (/v1/catalyst/*)           │   │                                         │
└───────────────────────────────┘   └─────────────────────────────────────────┘
                    │                               │
        ┌───────────┴───────────┐                   │
        ▼                       ▼                   ▼
┌───────────────┐     ┌───────────────┐     ┌───────────────┐
│ PostgreSQL    │     │ Supabase      │     │ MinIO S3      │
│ Iceberg       │     │ PostgreSQL    │     │ Data Files    │
│ Catalog       │     │ + GoTrue      │     │ (Parquet)     │
│ (in-cluster)  │     │ (in-cluster)  │     │ 192.168.1.5   │
└───────────────┘     └───────────────┘     └───────────────┘
```

### Service Ports

All ports are **in-cluster** (ClusterIP). External access is via Traefik ingress on 443 (or NodePort where noted).

| Service | Port | Description |
|---------|------|-------------|
| **Python API** | 8000 | REST API, Iceberg REST Catalog |
| **Rust Flight** | 8816 | Arrow Flight gRPC (high-performance data plane) |
| **Rust HTTP** | 8817 | HTTP REST API (browser access to Rust data plane) |
| **UI** | 3000 | Next.js frontend |
| **Supabase Auth** | 9999 | JWT authentication (GoTrue) — internal only; UI proxies through API |
| **Serving** | 8000 | Model Serving control plane (registry, validation, deploy orchestration) |
| **Serving Router** | 8000 | Model inference data plane — `serve.foundry.<domain>` / in-cluster `catalyst-serving` |
| **Shield** | 8818 | Data policy engine |
| **Iceberg Catalog DB** | 5432 | PostgreSQL (service: `postgres`) |
| **App DB** | 5432 | Supabase PostgreSQL (service: `supabase-db`) |
| **Valkey** | 6379 | Redis-compatible cache |
| **Terminal** | 7681 | ttyd + Claude CLI (proxied via API) |
| **Prometheus** | 9090 | Internal; NodePort 30090 on 192.168.1.80 for external Grafana |
| **Registry** | 5000 | NodePort 30500 — in-cluster container registry |

> **Note:** The legacy Python Flight server (port 8815) is no longer deployed in k3s. The Rust Flight server is the sole Arrow Flight endpoint.

**Database Architecture (Two Separate Databases):**

| Database | Service | Purpose | Required |
|----------|---------|---------|----------|
| **Iceberg Catalog DB** | `postgres:5432` | Apache Iceberg metadata (table definitions, snapshots, partitions) and Views module tables. | Optional (can use external) |
| **Supabase App DB** | `supabase-db:5432` | ALL datalake and application data (see below). | Required |
| **Supabase Auth** | `supabase-auth:9999` | JWT authentication via GoTrue | Required |

**Supabase App DB stores:**
- Storage: `storage_buckets` (S3 bucket configs with tier-based routing)
- Configuration: `app_config`, `feature_flags`, `config_audit_log`
- Authentication (GBAC): `users`, `roles`, `groups`, `role_permissions`, `group_permissions`, `user_groups`, `service_accounts`, `personal_api_keys`, `auth_audit_log`
- Gists: `gists`, `gist_tags`, `gist_versions`, `gist_stars`
- Scheduler: `scheduled_jobs`, `job_executions`, `worker_pools`
- Reactors: `reactors`, `workloads`
- MCP sign-in (OAuth 2.1 authorization server): `oauth_resources`, `oauth_clients`, `oauth_grants`, `oauth_authorization_codes`, `oauth_tokens` (codes and tokens as SHA-256 only; see [docs/specs/mcp-sign-in.md](docs/specs/mcp-sign-in.md))

**Iceberg Catalog DB stores:**
- PyIceberg internal tables (catalog metadata)
- Table schemas and partition specs
- Snapshot metadata and manifest lists
- Views: `views`, `view_schemas`, `view_versions`, `view_version_log`, `view_tags`, `view_tag_associations`, `view_group_access`, `view_stars`

## Data Model

Hierarchical namespace structure aligned with Apache Iceberg conventions:

```
Catalog → Namespace → Table → Fields
```

- **Catalog**: Top-level logical grouping (e.g., `sales`, `baseball`, `analytics`)
- **Namespace**: Domain-specific grouping within a catalog (e.g., `mlb`, `nfl`, `fantasy`). Each namespace has a **tier attribute** that determines storage routing:
  - `Bronze` - Raw, unprocessed data
  - `Silver` - Cleaned, validated data
  - `Gold` - Aggregated, business-ready data
  - `Sandbox` - Experimentation
- **Table**: Iceberg table containing data
- **View**: Saved SQL query referencing tables (displayed with Eye icon in purple across UI)
- **Fields**: Columns with types (string, long, double, boolean, timestamp, date)

**Namespace Naming Convention**: Names reflect the domain and data quality stage:
| Suffix | Tier | Example | Purpose |
|--------|------|---------|---------|
| `_raw` | Bronze | `mlb_raw` | Raw ingested data |
| `_cleaned` | Silver | `mlb_cleaned` | Validated, cleaned data |
| *(none)* | Gold | `mlb` | Final, business-ready data |

**General Naming Rules**: All names must be lowercase, start with a letter, and contain only letters, numbers, and underscores.

**Table Identifier Format**: `catalog.namespace.table` (e.g., `baseball.mlb_raw.batting`)
**View Identifier Format**: `catalog.namespace.view` (e.g., `baseball.mlb.pitchers`)

**Data Flow Example**:
```
baseball.mlb_raw.batting      →  ingest raw data
baseball.mlb_cleaned.batting  →  transform/validate
baseball.mlb.batting          →  aggregated, business-ready
```

## Project Structure

```
CatalystPlatform/
├── api/                     # FastAPI backend (see api/CLAUDE.md)
│   ├── main.py              # Application entry point
│   ├── middleware/          # Auth, metrics, permissions, timeout
│   └── routes/              # API endpoints
│       ├── iceberg_rest.py  # Iceberg REST Catalog API
│       ├── compute_admin.py # Compute module admin endpoints
│       ├── compute_ws.py    # Compute WebSocket (logs, exec)
│       └── workspaces.py    # Workspaces module
├── config/
│   └── settings.py          # S3 and catalog configuration
├── core/                    # Business logic
│   ├── catalog.py           # Iceberg catalog management
│   ├── iceberg_rest_adapter.py
│   ├── query.py             # DuckDB query execution
│   ├── compute/             # k8s-backed compute provisioning
│   │   ├── k8s_client.py    # Kubernetes API client
│   │   ├── kaniko_builder.py # In-cluster image builds
│   │   ├── provisioner.py   # Workspace provisioning
│   │   └── reconciler.py    # State reconciliation
│   └── *_repository.py
├── models/                  # Pydantic models (compute.py, audit.py, ...)
├── tests/
├── ui/                      # Next.js frontend (see ui/CLAUDE.md)
│   ├── Dockerfile           # Standalone Next.js build
│   ├── src/app/             # Pages (incl. /compute, /workspaces)
│   ├── src/components/      # React components (incl. compute/, workspaces/)
│   └── src/types/
├── rust-flight/             # Rust Flight server (data plane)
│   ├── Dockerfile
│   └── src/
├── shield/                  # Data policy engine (Go)
│   └── Dockerfile
├── terminal/                # Terminal container working directory
├── docker/                  # Infrastructure
│   ├── compute-runtimes/    # Workspace runtime images (jupyterlab,
│   │                        #   code-server, marimo, python-app, node-app, mlserver)
│   ├── postgres/init/       # Iceberg catalog init SQL (mounted as ConfigMap)
│   ├── supabase/            # App DB init SQL + migrations (ConfigMap)
│   └── terminal/            # Terminal container
├── k8s/                     # ── Kubernetes manifests (see k3sdocs/) ──
│   ├── Makefile             # Build & deploy automation
│   ├── namespace.yaml
│   ├── data/                # postgres, valkey, flight-rust
│   ├── system/              # api, ui, supabase-*, shield, terminal,
│   │                        #   scheduler-worker, compute-controller-rbac
│   ├── frontend/            # ui
│   ├── observability/       # prometheus, alertmanager, exporters
│   ├── ingress/             # Traefik Ingress rules
│   ├── registry/            # In-cluster container registry
│   ├── configmaps/          # Prometheus + Alertmanager config
│   └── secrets/             # Secret templates (real values not in git)
├── k3sdocs/                 # k3s migration & operations documentation
│   ├── overview.md          # Cluster architecture & decisions
│   ├── architecture.md      # Service topology, resources, networking
│   ├── deployment-guide.md  # Step-by-step deploy
│   ├── operations.md        # Day-to-day runbook
│   ├── troubleshooting.md
│   ├── dockerfiles.md
│   ├── environment-variables.md
│   └── files-changed.md
├── docs/                    # Product documentation
├── Dockerfile               # Python API image (also used by scheduler-worker)
├── ui/Dockerfile            # Next.js standalone UI image
└── .env.example             # Template for .env (used for local dev only)
```

## Quick Start

### Endpoints

| Service | URL |
|---------|-----|
| UI | https://catalyst.atom.splittingatom.io |
| API | https://catalyst-api.atom.splittingatom.io |
| API Docs (Swagger) | https://catalyst-api.atom.splittingatom.io/docs |
| Flight HTTP | https://catalyst-flight.atom.splittingatom.io |
| Foundry App Launcher | https://apps.foundry.atom.splittingatom.io |
| Model Serving | https://serve.foundry.atom.splittingatom.io |
| Prometheus | http://192.168.1.80:30090 |
| Rancher | https://rancher.atom.splittingatom.io |

### Cluster Access

```bash
# SSH to the control plane node
ssh claude@compute1.atom.splittingatom.io

# All kubectl commands require sudo. kubectl works ONLY on compute1: the
# other nodes are agents with no kubeconfig.
sudo kubectl get pods -n catalyst
sudo kubectl logs -f deployment/api -n catalyst
sudo kubectl rollout restart deployment/api -n catalyst
```

### Deploying Code Changes

```bash
# 1. Sync source to the BUILD HOST, compute5 (455 GB root disk, Docker 29.4).
#    Do not build on compute1: its 115 GB root fills with build leftovers and
#    DiskPressure on the control plane stalls the whole cluster.
rsync -avz --exclude='node_modules' --exclude='.next' --exclude='.git' \
  --exclude='__pycache__' --exclude='.env' \
  ./ claude@compute5.atom.splittingatom.io:~/catalyst-src/

# 2. On compute5, rebuild and push the relevant image. `localhost:30500` is a
#    NodePort, so the same image name and digest work from every node.
ssh claude@compute5.atom.splittingatom.io
cd ~/catalyst-src

# API (the scheduler-worker AND compute deployments share this image)
# GIT_SHA feeds GET /health/build (the header Platform Status dialog);
# ~/catalyst-src has no .git, so compute the sha locally and substitute it:
sudo docker build --build-arg GIT_SHA=<git-rev-parse-HEAD> \
  -t localhost:30500/catalyst/api:latest -f Dockerfile .
sudo docker push localhost:30500/catalyst/api:latest

# 3. Roll out from compute1 (kubectl is only there):
#      ssh claude@compute1.atom.splittingatom.io
#
# ⚠️ The api, scheduler-worker, AND compute deployments are pinned to an image
# DIGEST, not :latest — `kubectl rollout restart` silently redeploys the OLD
# image, so you MUST set the new digest explicitly on each. compute runs
# services.compute.main (the Foundry control plane) from this same api image;
# it was digest-pinned after a stray `:latest` rebuild reintroduced a /metrics
# event-loop crashloop (WS 7c7fcef6) — pinning stops any `:latest` push from
# silently regressing it on the next restart.
# Take the sha256 digest printed by `docker push` and set it explicitly
# (container names: api → "api", scheduler-worker → "worker", compute → "compute"):
NEW=localhost:30500/catalyst/api@sha256:<digest-from-push-output>
sudo kubectl set image deployment/api api=$NEW -n catalyst
sudo kubectl set image deployment/scheduler-worker worker=$NEW -n catalyst
sudo kubectl set image deployment/compute compute=$NEW -n catalyst
sudo kubectl set image deployment/duckdb-query duckdb-query=$NEW -n catalyst   # also digest-pinned on the api image
sudo kubectl rollout status deployment/api -n catalyst
sudo kubectl rollout status deployment/compute -n catalyst

# UI uses :latest with imagePullPolicy Always, so a restart is enough.
# UI requires NEXT_PUBLIC_* build args (see k3sdocs/dockerfiles.md) and
# takes the same GIT_SHA build arg for its /api/build-info endpoint.
# ⚠️ UI build context is the REPO ROOT (monorepo workspaces: ui + packages/*):
#   sudo docker build -f ui/Dockerfile <build-args...> -t localhost:30500/catalyst/ui:latest .
sudo kubectl rollout restart deployment/ui -n catalyst

# flight-rust is ALSO digest-pinned and runs 3–6 replicas under an HPA (CAT-258).
# Build context is ./rust-flight; deploy with
#   sudo kubectl set image deployment/flight-rust flight-rust=localhost:30500/catalyst/flight-rust@sha256:<digest> -n catalyst
# The k8s/ manifests for the digest-pinned deployments carry the live digest
# (pinned 2026-12-27); after `kubectl set image`, update the manifest's digest
# in the same change, or a later `kubectl apply` reverts the image.
# Entra SSO: the api env needs SSO_ENCRYPTION_KEY from Secret catalyst-sso-key (created 2026-12-05;
# rotating it makes stored provider client secrets unreadable). The workspaces-bff and workspaces-app
# deployments are digest-pinned too (container names bff / workspaces-app).
# Other images: shield (./shield), flight-rust (-f rust-flight/Dockerfile),
# terminal (-f docker/terminal/Dockerfile)
```

For deploying from scratch, see [k3sdocs/deployment-guide.md](k3sdocs/deployment-guide.md). For day-to-day operations (logs, exec, scaling, backups), see [k3sdocs/operations.md](k3sdocs/operations.md).

### Local Development

For iterating on backend code without a cluster round-trip, run the API and UI directly against the in-cluster databases (requires VPN/LAN access and an entry in `.env`):

```bash
POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload > /tmp/api.log 2>&1 &
cd ui && npm run dev > /tmp/ui.log 2>&1 &
```

Local UI: http://localhost:3000 — Local API: http://localhost:8000

### Accounts

| Account | Email | Role |
|---------|-------|------|
| Admin | admin@splittingatom.com | super_admin |
| AI Test | claude@splittingatom.com | user |

The `claude@splittingatom.com` account is for AI/automated testing only.

**Passwords are never written in this repo, which is public.** The test account's password is
`CATALYST_TEST_PASSWORD` in the factory vault's `Secrets/catalyst.env`; load it with
`set -a; . <vault>/Secrets/catalyst.env; set +a`. Scripts and tests read it from the environment.
The admin password is held by the owner only: ask, do not guess, since failed sign-ins lock the account.

## Technology Stack

| Layer | Technologies |
|-------|-------------|
| **Orchestration** | k3s (Kubernetes), Traefik ingress, cert-manager, Longhorn storage, Rancher |
| **Frontend** | Next.js 15 (standalone build), React 19, shadcn/ui, Tailwind, CodeMirror 6, ECharts |
| **Backend (Python)** | FastAPI, PyIceberg, DuckDB, Polars, PyArrow, Arrow Flight |
| **Backend (Rust)** | Arrow Flight, DataFusion, iceberg-rust, tokio, tonic |
| **Data Storage** | MinIO at 192.168.1.5 (S3-compatible, external) for Parquet files. Bucket configs in `storage_buckets` table. |
| **Iceberg Catalog** | PostgreSQL 16 (in-cluster, service `postgres:5432`) — Iceberg metadata only |
| **App Database** | Supabase PostgreSQL 15 (in-cluster, service `supabase-db:5432`) — All datalake/app data |
| **Auth** | Supabase GoTrue (in-cluster, service `supabase-auth:9999`), JWT, API keys |
| **Compute / Workspaces** | Kubernetes-native provisioning via `core/compute/` (k8s_client, kaniko_builder) |
| **Model Serving** | `services/serving` control plane + `catalyst-serving-router` data plane; MLServer pods as Runtime type `model` (see [docs/workspaces/model-serving.md](docs/workspaces/model-serving.md)) |
| **Terminal** | xterm.js, ttyd 1.7.7, Claude CLI, Debian bookworm-slim container |
| **Monitoring** | Prometheus (in-cluster, NodePort 30090), Alertmanager, Node Exporter (DaemonSet), external Grafana |

## Iceberg REST Catalog API

The Python API exposes an Iceberg REST Catalog at `/v1/catalyst/*` that allows external tools
(like the Rust Flight server or Trino) to interact with the catalog.

### Key Endpoints

| Endpoint | Description |
|----------|-------------|
| `GET /v1/config` | Catalog configuration |
| `GET /v1/catalyst/namespaces` | List namespaces |
| `GET /v1/catalyst/namespaces/{ns}/tables` | List tables in namespace |
| `GET /v1/catalyst/namespaces/{ns}/tables/{table}` | Load table metadata + S3 credentials |

### S3 Credentials in Table Load Response

**CRITICAL**: The `GET .../tables/{table}` endpoint returns S3 credentials in the `config` field:

```json
{
  "metadata-location": "s3://bucket/warehouse/ns/table/metadata/v2.metadata.json",
  "metadata": { /* full Iceberg TableMetadata */ },
  "config": {
    "s3.endpoint": "http://minio:9000",
    "s3.region": "us-east-1",
    "s3.access-key-id": "resolved-from-storage_buckets",
    "s3.secret-access-key": "decrypted-credential"
  }
}
```

This allows the Rust Flight server to read Parquet files directly from S3.

## Key Conventions

### SQL Queries
Tables use `catalog.namespace.table` notation:
```sql
SELECT * FROM baseball.mlb.batting LIMIT 10
```

### Authentication & Authorization (GBAC)
- Controlled by `auth_enabled` feature flag (disabled by default)
- **Group-Based Access Control (GBAC)**: Users inherit permissions through group membership
  - Groups can have an assigned role (members inherit all role permissions)
  - Groups can have permission overrides (extend or specialize the role)
  - Permission resolution: MAX(user direct role, group roles, group overrides)
- When enabled, use `Authorization: Bearer <jwt_token>` header
- Service accounts use `X-API-Key: sk_live_...` header
- Personal API keys use `X-API-Key: pk_live_...` header (self-service, 1-365 days or never)
- **Per-module authentication**: When auth is enabled, individual modules can be configured for public access
- See [docs/authentication.md](docs/authentication.md) and [docs/personal-api-keys.md](docs/personal-api-keys.md)

### Multi-Bucket Storage
Tables are stored in different S3 buckets based on the namespace's tier attribute:
| Tier | S3 Bucket | Example Namespace |
|------|-----------|-------------------|
| Bronze | `catalystbronze` | `mlb_raw` |
| Silver | `catalystsilver` | `mlb_cleaned` |
| Gold | `catalyst` | `mlb` |

Each bucket has its own credentials stored in the `storage_buckets` table. When loading tables via the catalog API, credentials are automatically resolved based on the namespace's tier attribute.

### Configuration
- Environment variables in `.env` (use `.env.example` as template)
- Database-backed config via `/config/v2/*` endpoints
- See [docs/configuration.md](docs/configuration.md)

### API Response Format
All data endpoints return JSON with columnar data:
```json
{
  "schema": [{"name": "player_id", "type": "string"}],
  "data": {"player_id": ["abc", "def"], "year": [2020, 2021]},
  "row_count": 2,
  "total_count": 5000
}
```

## Documentation

### k3s Cluster
| Document | Description |
|----------|-------------|
| [k3sdocs/overview.md](k3sdocs/overview.md) | Cluster nodes, migration scope, key decisions |
| [k3sdocs/architecture.md](k3sdocs/architecture.md) | Service topology, resource allocation, networking, secrets |
| [k3sdocs/deployment-guide.md](k3sdocs/deployment-guide.md) | Step-by-step deploy from scratch |
| [k3sdocs/operations.md](k3sdocs/operations.md) | Day-to-day runbook (logs, restarts, backups, secret rotation) |
| [k3sdocs/k3s-1.35-upgrade.md](k3sdocs/k3s-1.35-upgrade.md) | Upgrade to k3s 1.35 and then 1.36 (CAT-328): live versions, compatibility of each component, what must be upgraded first, runbook and rollback. On 1.35.12 since 2026-12-30; read section 5a before the step to 1.36 |
| [k3sdocs/troubleshooting.md](k3sdocs/troubleshooting.md) | Known issues and fixes encountered during the migration |
| [k3sdocs/dockerfiles.md](k3sdocs/dockerfiles.md) | API + UI Dockerfile details and required build args |
| [k3sdocs/environment-variables.md](k3sdocs/environment-variables.md) | Env var mapping from Docker Compose to k8s |

### Application
| Document | Description |
|----------|-------------|
| [docs/iceberg.md](docs/iceberg.md) | Apache Iceberg features: partitioning, time travel, schema evolution |
| [docs/iceberg-table-discovery.md](docs/iceberg-table-discovery.md) | Scan S3 buckets for existing Iceberg tables and adopt them into the catalog |
| [docs/api-reference.md](docs/api-reference.md) | REST API endpoints |
| [docs/hadron.md](docs/hadron.md) | Hadron work management: API connection, agent workflow, ticket lifecycle |
| [docs/architecture.md](docs/architecture.md) | System architecture overview |
| [docs/databases.md](docs/databases.md) | PostgreSQL database architecture and monitoring |
| [docs/datalake-storage.md](docs/datalake-storage.md) | Multi-bucket S3 storage and file browser |
| [docs/authentication.md](docs/authentication.md) | Auth system and permissions |
| [docs/personal-api-keys.md](docs/personal-api-keys.md) | Self-service API keys for automation |
| [docs/sso-entra-setup.md](docs/sso-entra-setup.md) | Microsoft Entra ID single sign-on (OIDC): app registration, app-role → GBAC mappings, break-glass, troubleshooting; design in [docs/specs/entra-sso-oidc.md](docs/specs/entra-sso-oidc.md) |
| [docs/mcp/sign-in.md](docs/mcp/sign-in.md) | Sign-in for the MCP servers (OAuth 2.1): connecting Claude Code and Kaiju, the administrator settings and off switch, operating an MCP server with sign-in, what another product's MCP server must do; design in [docs/specs/mcp-sign-in.md](docs/specs/mcp-sign-in.md) |
| [docs/external-integration/isotope-sign-in.md](docs/external-integration/isotope-sign-in.md) | Setting up Catalyst as the identity source for Isotope: groups, OAuth resource and client, directory account (Hadron has [its own](docs/external-integration/hadron-sign-in.md)) |
| [docs/configuration.md](docs/configuration.md) | Environment and config management |
| [docs/monitoring.md](docs/monitoring.md) | Prometheus metrics, Grafana dashboards, alerting |
| [docs/catalog-health.md](docs/catalog-health.md) | Catalog health checks and auto-repair |
| [docs/query.md](docs/query.md) | SQL query execution |
| [docs/lake-sql/](docs/lake-sql/README.md) | **Writing lake SQL** — benchmarked best practices for DuckDB + DataFusion (routing, pushdown literal rules, BI recipes, bronze→silver→gold CTAS chunking, dialect portability); source for agent skills |
| [docs/ingestion.md](docs/ingestion.md) | Data ingestion (file and API) |
| [docs/ingestion/flight-put.md](docs/ingestion/flight-put.md) | Arrow Flight uploads (DoPut) into Iceberg tables: descriptor, permissions, limits, errors; off by default |
| [docs/workspaces/](docs/workspaces/README.md) | Catalyst Foundry (standalone product): overview, getting started, developer guide for lake access |
| [docs/workspaces/model-serving.md](docs/workspaces/model-serving.md) | Model Serving: deploy models as versioned REST endpoints (`model` Runtime type, serving router, inference log) |
| [docs/workspaces/application-deploys.md](docs/workspaces/application-deploys.md) | Application deploys: git-ref deploy and rollback run in the background (`compute_app_deploys`); start, poll the status, what each step leaves behind when it fails |
| [docs/workspaces/automl.md](docs/workspaces/automl.md) | AutoML: per-project no-code model building (automl-studio workload) — CSV in, in-container training, artifacts to repo `/models`, one-click deploy to Model Serving |
| [docs/workspaces/ssh-access.md](docs/workspaces/ssh-access.md) | SSH into running development Runtimes (terminal / VS Code Remote-SSH): key registration, endpoint discovery, troubleshooting |
| [docs/workspaces/container-builds.md](docs/workspaces/container-builds.md) | How runtime images are built (Kaniko pipeline, no-context Dockerfile rules, executor pinning + refresh runbook) |
| [docs/ingestion/dropzone.md](docs/ingestion/dropzone.md) | S3 drop-zone: files under `landing/{catalog}/{ns}/{table}/` load into tables (webhook, standing job per table, `dropzone_rules`); off until `dropzone_enabled` |
| [docs/views.md](docs/views.md) | Saved SQL queries as reusable views |
| [docs/feature-store.md](docs/feature-store.md) | Feature Store: entities, feature views, table-property projection |
| [docs/health-monitor.md](docs/health-monitor.md) | Health monitor with self-healing and sparkline history |
| [docs/event-hub.md](docs/event-hub.md) | Event Hub real-time event publishing (Valkey Streams) |
| [docs/event-hub-agent-development.md](docs/event-hub-agent-development.md) | Event Hub AI agent development guide |
| [docs/event-driven-agents.md](docs/event-driven-agents.md) | Reactions (event→agent dispatcher), headless Agent Runtimes, and the Event Hub Console |
| [docs/building-event-driven-agents.md](docs/building-event-driven-agents.md) | **Developer cookbook** — build recipes (first Reaction → acting agent → multi-hop cascade) grounded in the 3 working demos |
| [docs/terminal-spec.md](docs/terminal-spec.md) | Browser-based terminal with Claude CLI |
| [docs/competitive-positioning.md](docs/competitive-positioning.md) | Comparison vs Dremio, Starburst, Cloudera |

## Subdirectory Instructions

- **api/CLAUDE.md** - Backend implementation details
- **ui/CLAUDE.md** - Frontend patterns and components
- **docker/CLAUDE.md** - Infrastructure and services

## Logs

All service logs are pulled from Kubernetes:

```bash
# Follow logs for a service
sudo kubectl logs -f deployment/api -n catalyst
sudo kubectl logs -f deployment/ui -n catalyst
sudo kubectl logs -f deployment/flight-rust -n catalyst
sudo kubectl logs -f deployment/shield -n catalyst
sudo kubectl logs -f deployment/scheduler-worker -n catalyst

# StatefulSets (use pod name, not deployment)
sudo kubectl logs -f postgres-0 -n catalyst
sudo kubectl logs -f supabase-db-0 -n catalyst

# Last N lines
sudo kubectl logs deployment/api -n catalyst --tail=200

# Previous (crashed) container
sudo kubectl logs <pod-name> -n catalyst --previous
```

The UI also exposes a Logs tab that aggregates these via the API.

## Cluster Operations

Common commands when working against the live cluster:

```bash
# What's running
sudo kubectl get pods -n catalyst
sudo kubectl get pods -n catalyst -o wide   # show node placement

# Restart a service after pushing a new image
sudo kubectl rollout restart deployment/<name> -n catalyst
sudo kubectl rollout status  deployment/<name> -n catalyst

# Exec into a pod
sudo kubectl exec -it deployment/api  -n catalyst -- /bin/bash
sudo kubectl exec -it postgres-0      -n catalyst -- psql -U catalyst -d iceberg_catalog
sudo kubectl exec -it supabase-db-0   -n catalyst -- psql -U supabase  -d supabase

# Inspect events / failures
sudo kubectl describe pod <pod-name> -n catalyst
sudo kubectl get events -n catalyst --sort-by=.lastTimestamp | tail -20
```

Deployment names: `api`, `ui`, `flight-rust`, `shield`, `terminal`, `scheduler-worker`, `serving` (Model Serving control plane), `catalyst-serving-router` (model inference data plane), `compute` (Foundry control plane — `services.compute.main`, shares the api image, digest-pinned), `supabase-auth`, `alertmanager`, `registry`, `postgres-exporter-catalog`, `postgres-exporter-app`. StatefulSets: `postgres`, `supabase-db`, `valkey`, `prometheus`. DaemonSet: `node-exporter`.

For full operational guidance (image rebuilds, secret rotation, backups, restores, ConfigMap updates), see [k3sdocs/operations.md](k3sdocs/operations.md). For known issues and fixes, see [k3sdocs/troubleshooting.md](k3sdocs/troubleshooting.md).

### Coordinating with Other Agents

When multiple Claude agents are working on Catalyst, restarting a shared deployment will affect everyone. Be explicit in commit messages and Hadron notes about what you're rolling out, and prefer `kubectl rollout status` to confirm the new pod is healthy before moving on. The legacy `scripts/coord.sh` and `scripts/restart-api.sh` were designed for the single-host Docker Compose setup and are not used in the k3s deployment.
