# Data Policies (Shield)

Fine-grained data access control for Catalyst, replacing Apache Ranger with a lightweight Go microservice.

## Overview

Catalyst Shield evaluates data access policies at query time. Both the Python API and Rust Flight server call Shield before executing queries. Policies are stored in PostgreSQL (Supabase App DB) and administered via REST API + UI.

**Default behavior**: No policy = full access (allow-all). Policies only restrict.

**Fail-open**: If Shield is unreachable, queries are allowed (logged as warning).

## Architecture

```
┌──────────────────────┐         ┌──────────────────────────┐
│  Python API :8000    │         │  Rust Flight :8816       │
│  core/query.py       │         │  query/executor.rs       │
│                      │         │                          │
│  Before query exec:  │         │  Before query exec:      │
│  → Call Shield       │         │  → Call Shield           │
└──────────┬───────────┘         └────────────┬─────────────┘
           │ HTTP                              │ HTTP
           ▼                                   ▼
┌──────────────────────────────────────────────────────────────┐
│                    Shield (Go) :8818                          │
│                                                              │
│  POST /evaluate  — Evaluate table access for a user          │
│  CRUD /policies  — Policy administration                     │
│  GET  /audit     — Query audit log                           │
│                                                              │
│  In-memory LRU cache (5 min TTL, 10K entries)               │
│  Async audit log writer (buffered batch inserts)             │
└──────────────────────────┬───────────────────────────────────┘
                           │
                           ▼
              Supabase App DB :5433 (PostgreSQL)
```

## Feature Flag

Shield is controlled by the `data_policies` feature flag:

```bash
# Enable
curl -X POST http://localhost:8000/config/v2/flags/data_policies/toggle

# Check status
curl http://localhost:8000/config/v2/flags
```

When disabled, Python and Rust skip the Shield call entirely (zero overhead).

The Rust Flight server uses an environment variable (`SHIELD_ENABLED=true`) since it doesn't access the feature flag database.

## Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `SHIELD_URL` | `http://localhost:8818` | Shield service URL |
| `SHIELD_TIMEOUT` | `5` | Request timeout in seconds |
| `SHIELD_ENABLED` | `false` | Enable Shield in Rust Flight server |

## Policy Model

### Policy Fields

| Field | Type | Description |
|-------|------|-------------|
| `name` | string | Unique policy name |
| `description` | string | Optional description |
| `policy_type` | enum | `access`, `masking` (Phase 2), `row_filter` (Phase 3) |
| `catalog_pattern` | string | Catalog pattern (supports `*` wildcards) |
| `namespace_pattern` | string | Namespace pattern |
| `table_pattern` | string | Table pattern |
| `effect` | enum | `allow` or `deny` |
| `priority` | int | Higher = evaluated first |
| `is_enabled` | bool | Whether the policy is active |

### Principals

Each policy has assigned principals (users or groups). A policy only applies to users who match its principal list.

### Pattern Matching

- `*` matches everything
- `mlb_*` matches `mlb_raw`, `mlb_cleaned`, etc.
- `batting` matches only `batting` (exact match)

## Evaluation Logic

For each table in a query:

1. If user is `super_admin` → **allow** (skip evaluation)
2. If `data_policies` feature flag is disabled → **allow**
3. Find all enabled policies matching the table pattern
4. Filter to policies where the user or user's groups are principals
5. Sort by priority (descending)
6. If any **DENY** policy matches → **deny** (deny-overrides)
7. If no policies match → **allow** (default-allow)
8. If only **ALLOW** policies match → **allow**

All evaluations are logged to the audit trail (async, buffered).

## Admin API

All endpoints require `super_admin` access and the `data_policies` feature flag to be enabled.

Base path: `/data-policies`

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/data-policies` | List all policies |
| `POST` | `/data-policies` | Create a policy |
| `GET` | `/data-policies/{id}` | Get policy details |
| `PUT` | `/data-policies/{id}` | Update a policy |
| `DELETE` | `/data-policies/{id}` | Delete a policy |
| `GET` | `/data-policies/audit` | Query audit log |
| `POST` | `/data-policies/cache/invalidate` | Clear Shield's LRU cache |

### Create Policy Example

```bash
curl -X POST http://localhost:8000/data-policies \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "deny-pii-for-analysts",
    "description": "Block analysts from accessing PII tables",
    "policy_type": "access",
    "catalog_pattern": "*",
    "namespace_pattern": "*",
    "table_pattern": "pii_*",
    "effect": "deny",
    "priority": 100,
    "is_enabled": true,
    "group_ids": ["<analyst-group-uuid>"],
    "user_ids": []
  }'
```

### Audit Log Query

```bash
# All recent evaluations
curl http://localhost:8000/data-policies/audit \
  -H "Authorization: Bearer <token>"

# Filter by user
curl "http://localhost:8000/data-policies/audit?user_id=<uuid>&limit=50" \
  -H "Authorization: Bearer <token>"

# Filter by table
curl "http://localhost:8000/data-policies/audit?table=baseball.mlb.batting" \
  -H "Authorization: Bearer <token>"
```

## UI

The Data Policies admin page is at **Settings > Data Policies** (accessible to super admins).

### Policies Tab

- Lists all policies with name, resource pattern, effect, priority, status
- Create/edit policies with a dialog form
- Toggle policy enabled/disabled
- Delete policies

### Audit Log Tab

- Filterable table of recent policy evaluations
- Shows timestamp, user, table, decision (allow/deny), matched policy, reason

## Database Schema

Tables are created by migration `docker/supabase/init/14-data-policies-schema.sql`:

- `data_policies` — Policy definitions
- `policy_principals` — User/group assignments per policy
- `policy_audit_log` — Evaluation audit trail

## Docker

Shield runs as a container in `docker-compose.system.yml`:

```bash
# Start Shield with other system services
docker compose -f docker-compose.system.yml up shield -d

# Check health
curl http://localhost:8818/health
```

## Roadmap

| Phase | Feature | Status |
|-------|---------|--------|
| 1 | Table-level access control | Implemented |
| 2 | Column masking (hash, redact, nullify) | Planned |
| 3 | Row-level filtering (WHERE injection) | Planned |
| 4 | Tag-based policies / ABAC | Planned |
| 5 | gRPC transport, performance optimization | Planned |

## Troubleshooting

### Shield not responding

```bash
# Check if Shield container is running
docker ps | grep shield

# Check Shield logs
docker logs catalyst-shield

# Verify database connectivity
docker exec catalyst-shield wget -q --spider http://localhost:8818/health
```

### Policies not being enforced

1. Verify the `data_policies` feature flag is enabled
2. Check that the policy's `is_enabled` field is `true`
3. Verify the user/group is assigned as a principal on the policy
4. Check pattern matching — use `*` for wildcard
5. Review the audit log for evaluation details

### Cache issues

If policy changes aren't taking effect immediately, invalidate the cache:

```bash
curl -X POST http://localhost:8000/data-policies/cache/invalidate \
  -H "Authorization: Bearer <token>"
```

The cache has a 5-minute TTL and auto-expires.
