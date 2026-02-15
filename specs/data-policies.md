# Data Policies Specification

## Overview

Catalyst Shield is a lightweight Apache Ranger replacement providing fine-grained data access control. It is implemented as a standalone Go microservice that evaluates policies at query time.

**Design principles:**
- Default-allow: No policy = full access
- Deny-overrides: Any matching deny policy blocks access
- Fail-open: Shield unavailability does not block queries
- Zero overhead when disabled: Feature flag skips all Shield calls

## Phase 1: Table-Level Access Control (Implemented)

### Database Schema

Migration: `docker/supabase/init/14-data-policies-schema.sql`

```sql
-- Enums
CREATE TYPE policy_effect AS ENUM ('allow', 'deny');
CREATE TYPE policy_type AS ENUM ('access', 'masking', 'row_filter');

-- Core policy table
CREATE TABLE data_policies (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL UNIQUE,
    description TEXT,
    policy_type policy_type NOT NULL DEFAULT 'access',
    catalog_pattern VARCHAR(255) NOT NULL DEFAULT '*',
    namespace_pattern VARCHAR(255) NOT NULL DEFAULT '*',
    table_pattern VARCHAR(255) NOT NULL DEFAULT '*',
    effect policy_effect NOT NULL DEFAULT 'deny',
    priority INTEGER NOT NULL DEFAULT 0,
    is_enabled BOOLEAN NOT NULL DEFAULT true,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Policy principals (who the policy applies to)
CREATE TABLE policy_principals (
    id SERIAL PRIMARY KEY,
    policy_id UUID NOT NULL REFERENCES data_policies(id) ON DELETE CASCADE,
    group_id UUID REFERENCES groups(id) ON DELETE CASCADE,
    user_id UUID REFERENCES users(id) ON DELETE CASCADE,
    CONSTRAINT chk_principal CHECK (
        (group_id IS NOT NULL AND user_id IS NULL) OR
        (group_id IS NULL AND user_id IS NOT NULL)
    ),
    CONSTRAINT uq_policy_principal UNIQUE (policy_id, group_id, user_id)
);

-- Audit log
CREATE TABLE policy_audit_log (
    id BIGSERIAL PRIMARY KEY,
    policy_id UUID,
    policy_name VARCHAR(255),
    user_id UUID NOT NULL,
    user_email VARCHAR(255),
    table_identifier VARCHAR(768),
    effect policy_effect NOT NULL,
    reason TEXT,
    ip_address INET,
    evaluated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

### Shield Service (Go)

**Port**: 8818

**Directory**: `shield/`

**Dependencies**: pgx/v5 (PostgreSQL), chi/v5 (HTTP router), golang-jwt/v5 (JWT validation)

**Endpoints:**

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/health` | None | Health check |
| POST | `/evaluate` | None | Evaluate table access |
| GET | `/policies` | JWT (admin) | List policies |
| POST | `/policies` | JWT (admin) | Create policy |
| GET | `/policies/{id}` | JWT (admin) | Get policy |
| PUT | `/policies/{id}` | JWT (admin) | Update policy |
| DELETE | `/policies/{id}` | JWT (admin) | Delete policy |
| GET | `/audit` | JWT (admin) | Query audit log |

**Evaluation request:**
```json
{
  "user_id": "uuid",
  "user_groups": ["group-uuid-1"],
  "is_super_admin": false,
  "tables": [
    {"catalog": "baseball", "namespace": "mlb", "table": "batting"}
  ]
}
```

**Evaluation response:**
```json
{
  "results": [
    {
      "table": "baseball.mlb.batting",
      "allowed": true,
      "matched_policy": "analysts-baseball-read",
      "column_masks": [],
      "row_filter": null
    }
  ]
}
```

**Caching**: LRU cache with 5-minute TTL and 10K max entries. Cache key is composed of user ID + group IDs + table identifier.

**Audit**: Async buffered writer with configurable batch size (default 50) and flush interval (default 5 seconds).

### Python Integration

**Client**: `core/data_policies/client.py` — synchronous HTTP client using httpx

**Query hook**: `api/routes/query.py` — `_check_data_policies()` called before query execution in both `execute_sql_query` and `execute_paginated_sql_query` endpoints.

**Flow:**
1. Check `data_policies` feature flag
2. Extract user from request state
3. Extract table references from SQL
4. Call `ShieldClient.check_table_access()`
5. Raise `PermissionError` if any table is denied
6. On Shield error: log warning, allow query (fail-open)

**Admin proxy**: `api/routes/data_policies.py` — proxies CRUD to Shield, requires `super_admin`.

### Rust Integration

**Client**: `rust-flight/src/policy/mod.rs` — async HTTP client using reqwest

**Query hook**: `rust-flight/src/query/executor.rs` — policy check in `execute_sql_with_token()` before registering tables.

**Flow:**
1. Check `SHIELD_ENABLED` config
2. Decode JWT to extract user_id, groups, is_super_admin
3. Extract table references from SQL
4. Call `ShieldClient::check_table_access()`
5. Return error if any table is denied
6. On Shield error: log warning, allow query (fail-open)

### UI

**Page**: `ui/src/app/settings/data-policies/page.tsx`

Tabs: Policies | Audit Log

- Policy CRUD with dialog forms
- Resource pattern fields (catalog, namespace, table)
- Effect selection (allow/deny)
- Priority and enabled toggle
- Audit log viewer with filtering

---

## Phase 2: Column Masking (Planned)

### Database

```sql
CREATE TYPE masking_type AS ENUM ('hash', 'nullify', 'redact', 'show_first_4', 'show_last_4', 'custom');

CREATE TABLE policy_column_masks (
    id SERIAL PRIMARY KEY,
    policy_id UUID NOT NULL REFERENCES data_policies(id) ON DELETE CASCADE,
    column_name VARCHAR(255) NOT NULL,
    masking_type masking_type NOT NULL,
    custom_expression TEXT
);
```

### Masking Types

| Type | SQL Transformation |
|------|-------------------|
| `hash` | `MD5(column)` |
| `nullify` | `NULL AS column` |
| `redact` | `'***' AS column` |
| `show_first_4` | `CONCAT(LEFT(column, 4), '****')` |
| `show_last_4` | `CONCAT('****', RIGHT(column, 4))` |
| `custom` | User-provided expression |

### Integration

Shield returns `column_masks` in evaluation response. Python/Rust rewrite the SELECT clause to wrap masked columns with the appropriate SQL transformation.

---

## Phase 3: Row-Level Filtering (Planned)

### Database

```sql
CREATE TABLE policy_row_filters (
    id SERIAL PRIMARY KEY,
    policy_id UUID NOT NULL REFERENCES data_policies(id) ON DELETE CASCADE,
    filter_expression TEXT NOT NULL
);
```

### User Context Variables

| Variable | Substitution |
|----------|-------------|
| `${user.id}` | Current user UUID |
| `${user.email}` | Current user email |
| `${user.groups}` | Comma-separated group names |

### Example

Filter expression: `department IN (${user.groups})`

Shield substitutes variables and returns the filter. Python/Rust inject it as a WHERE clause.

---

## Phase 4: Tag-Based Policies / ABAC (Planned)

### Database

```sql
CREATE TABLE resource_tags (
    id SERIAL PRIMARY KEY,
    catalog VARCHAR(255) NOT NULL,
    namespace VARCHAR(255) NOT NULL,
    table_name VARCHAR(255) NOT NULL,
    column_name VARCHAR(255),
    tag_key VARCHAR(100) NOT NULL,
    tag_value VARCHAR(255),
    UNIQUE (catalog, namespace, table_name, COALESCE(column_name, ''), tag_key)
);
```

### Policy Matching

Policies can specify required tags:
```json
{"tags": [{"key": "classification", "value": "PII"}]}
```

A policy matches if the table has all specified tags. Enables patterns like:
- "Deny access to all PII-tagged tables for group 'interns'"
- "Mask all columns tagged 'sensitive' for group 'analysts'"

---

## Phase 5: Performance Optimization (Planned)

- Upgrade to gRPC between Python/Rust and Shield (proto in `shield/proto/`)
- Benchmark target: <10ms p99 evaluation latency
- Connection pooling optimization
- Prometheus metrics for cache hit rate monitoring
- Load test: 1000 concurrent queries

---

## Files

### Created (Phase 1)

| File | Purpose |
|------|---------|
| `shield/` | Go policy microservice (16 files) |
| `docker/supabase/init/14-data-policies-schema.sql` | Database migration |
| `core/data_policies/__init__.py` | Python package |
| `core/data_policies/client.py` | Shield HTTP client |
| `core/data_policies/models.py` | Pydantic models |
| `api/routes/data_policies.py` | Admin API proxy |
| `rust-flight/src/policy/mod.rs` | Rust Shield client |
| `rust-flight/src/policy/models.rs` | Rust eval structs |
| `ui/src/app/settings/data-policies/page.tsx` | Admin UI |
| `ui/src/lib/data-policies-api.ts` | UI API client |
| `ui/src/types/data-policies.ts` | TypeScript types |
| `docs/data-policies.md` | User documentation |

### Modified (Phase 1)

| File | Change |
|------|--------|
| `api/main.py` | Register data_policies router |
| `api/middleware/auth.py` | Add endpoint module mapping |
| `api/routes/query.py` | Add Shield call before query execution |
| `rust-flight/src/config.rs` | Add ShieldConfig |
| `rust-flight/src/main.rs` | Initialize Shield client |
| `rust-flight/src/query/executor.rs` | Add policy check |
| `docker-compose.system.yml` | Add shield service |
| `.env.example` | Add Shield configuration |

## Verification Plan

1. **Unit tests**: Go engine evaluation logic (pattern matching, deny-overrides, default-allow)
2. **Integration tests**: Shield API with PostgreSQL (policy CRUD, evaluation)
3. **E2E test**:
   - Create a deny policy for `baseball.mlb.batting` for a test group
   - Add test user to that group
   - Execute `SELECT * FROM baseball.mlb.batting` via Python API → should get 403
   - Execute same query as super_admin → should succeed
   - Disable feature flag → both should succeed
4. **Rust path test**: Same via Arrow Flight gRPC
5. **UI test**: Create policy via UI, verify it appears in list
