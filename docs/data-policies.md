# Data Policies (Shield)

Fine-grained data access control for Catalyst. Shield is a lightweight Go microservice that enforces table-level access, column masking, and row-level filtering at query time.

## Overview

Catalyst Shield evaluates data policies before every query. Both the Python API and Rust Flight server call Shield, which decides whether to allow, deny, mask columns, or filter rows based on policy rules. Policies are stored in PostgreSQL (Supabase App DB) and administered via REST API or the Settings UI.

**Default behavior**: No policy = full access (allow-all). Policies only restrict.

**Fail-open**: If Shield is unreachable, queries are allowed (logged as warning). This ensures availability is not sacrificed for policy enforcement.

**Super admin bypass**: Super admins skip all policy evaluation. Their queries are never denied, masked, or filtered.

## Architecture

```
┌──────────────────────────┐         ┌──────────────────────────────┐
│  Python API :8000        │         │  Rust Flight :8816           │
│  api/routes/query.py     │         │  query/executor.rs           │
│                          │         │                              │
│  1. Call Shield /evaluate│         │  1. Call Shield /evaluate    │
│  2. Apply row filters    │         │  2. Apply row filters        │
│     (pre-query)          │         │     (pre-query)              │
│  3. Execute query        │         │  3. Execute query            │
│  4. Apply column masking │         │  4. Apply column masking     │
│     (post-query)         │         │     (post-query)             │
└────────────┬─────────────┘         └──────────────┬───────────────┘
             │ HTTP POST /evaluate                  │ HTTP POST /evaluate
             ▼                                      ▼
┌──────────────────────────────────────────────────────────────────────┐
│                        Shield (Go) :8818                             │
│                                                                      │
│  POST /evaluate         — Evaluate access, masking, and row filters  │
│  CRUD /policies         — Policy administration                      │
│  GET  /audit            — Query audit log                            │
│  POST /cache/invalidate — Clear in-memory caches                     │
│                                                                      │
│  Three in-memory LRU caches (5 min TTL, 10K entries each):          │
│    • Access cache    — allow/deny results per user+table             │
│    • Masking cache   — column masking directives per user+table      │
│    • Row filter cache — WHERE clause directives per user+table       │
│                                                                      │
│  Async audit log writer (buffered batch inserts, 50 entries/5s)     │
└──────────────────────────┬───────────────────────────────────────────┘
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
| `SHIELD_URL` | `http://localhost:8818` | Shield service URL (Python client) |
| `SHIELD_TIMEOUT` | `5` | Request timeout in seconds (Python client) |
| `SHIELD_ENABLED` | `false` | Enable Shield in Rust Flight server |
| `DATABASE_URL` | `postgres://...localhost:5433/postgres` | Shield's DB connection |
| `PORT` | `8818` | Shield listen port |
| `CACHE_TTL` | `300` | Cache entry TTL in seconds |
| `SUPABASE_JWT_SECRET` | (empty) | JWT validation secret |
| `AUDIT_BATCH_SIZE` | `50` | Audit log batch insert size |
| `AUDIT_FLUSH_SECONDS` | `5` | Audit log flush interval |
| `MASKING_HASH_SALT` | `catalyst-default-salt` | System-wide salt for hash masking |

## Policy Types

Shield supports three policy types, each addressing a different data security concern:

| Type | Purpose | When Applied | Effect |
|------|---------|-------------|--------|
| **Access** | Allow or deny table access | Before query | `allow` or `deny` |
| **Masking** | Obfuscate sensitive column values | After query | Always `allow` |
| **Row Filter** | Restrict visible rows via WHERE clauses | Before query | Always `allow` |

### Policy Fields

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `name` | string | Yes | Unique policy name |
| `description` | string | No | Human-readable description |
| `policy_type` | enum | Yes | `access`, `masking`, or `row_filter` |
| `catalog_pattern` | string | No | Catalog pattern, default `*` |
| `namespace_pattern` | string | No | Namespace pattern, default `*` |
| `table_pattern` | string | No | Table pattern, default `*` |
| `effect` | enum | Yes | `allow` or `deny` (forced to `allow` for masking/row_filter) |
| `priority` | int | Yes | 0-1000000, higher = evaluated first |
| `is_enabled` | bool | Yes | Whether the policy is active |
| `group_ids` | string[] | No | Group UUIDs this policy applies to |
| `user_ids` | string[] | No | User UUIDs this policy applies to |
| `masking_columns` | string[] | Masking only | Columns to mask (max 100) |
| `masking_function` | string | Masking only | `redact`, `hash`, `nullify`, or `partial` |
| `masking_config` | object | No | Function-specific config (e.g., `show_last`) |
| `filter_expression` | string | Row filter only | SQL WHERE clause (max 4000 chars) |

### Pattern Matching

Resource patterns determine which tables a policy applies to:

- `*` matches everything
- `mlb_*` matches `mlb_raw`, `mlb_cleaned`, etc. (prefix wildcard)
- `batting` matches only `batting` (exact, case-insensitive)

Only trailing `*` wildcards are supported.

**Examples:**

| catalog_pattern | namespace_pattern | table_pattern | Matches |
|----------------|-------------------|---------------|---------|
| `*` | `*` | `*` | All tables in all catalogs |
| `baseball` | `mlb` | `*` | All tables in `baseball.mlb` |
| `*` | `*` | `pii_*` | Tables starting with `pii_` in any catalog |
| `sales` | `*_raw` | `*` | All bronze-tier tables in the `sales` catalog |

### Principals

Each policy can be scoped to specific users or groups. If a policy has no principals, it applies to **everyone**.

- **Group-based**: Assign group UUIDs. All members of those groups are affected.
- **User-based**: Assign individual user UUIDs.
- **Everyone**: Leave both `group_ids` and `user_ids` empty.

## Access Policies

Access policies control whether a user can query a table at all. They evaluate to `allow` or `deny`.

### Evaluation Logic

For each table in a query:

1. If user is **super_admin** &rarr; allow (skip evaluation)
2. Find all enabled access policies matching the table pattern
3. Filter to policies where the user or user's groups are principals
4. Sort by priority (descending)
5. If any **DENY** policy matches &rarr; **deny** (deny-overrides)
6. If only **ALLOW** policies match &rarr; **allow**
7. If no policies match &rarr; **allow** (default-allow)

### Example: Block Analysts from PII Tables

```bash
curl -X POST http://localhost:8000/data-policies \
  -H "Authorization: Bearer $TOKEN" \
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
    "group_ids": ["<analyst-group-uuid>"]
  }'
```

### Example: Allow Only Data Team Access to Gold Tables

```bash
curl -X POST http://localhost:8000/data-policies \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "restrict-gold-to-data-team",
    "description": "Only the data team can access gold-tier tables",
    "policy_type": "access",
    "catalog_pattern": "*",
    "namespace_pattern": "mlb",
    "table_pattern": "*",
    "effect": "deny",
    "priority": 50,
    "is_enabled": true,
    "group_ids": []
  }'
```

Then create an allow policy for the data team at a higher priority:

```bash
curl -X POST http://localhost:8000/data-policies \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "allow-data-team-gold",
    "policy_type": "access",
    "catalog_pattern": "*",
    "namespace_pattern": "mlb",
    "table_pattern": "*",
    "effect": "allow",
    "priority": 100,
    "is_enabled": true,
    "group_ids": ["<data-team-group-uuid>"]
  }'
```

Since deny-overrides, the deny policy (priority 50) blocks everyone, but the allow policy (priority 100) lets the data team through.

## Column Masking

Masking policies obfuscate sensitive column values in query results. The original data is never exposed to the user. Masking is applied **after** query execution on the result set.

### Masking Functions

| Function | Output | Use Case |
|----------|--------|----------|
| `redact` | `***` | Hide values entirely |
| `hash` | `a1b2c3d4e5f6...` | Consistent pseudonymization (joinable) |
| `nullify` | `null` | Remove values completely |
| `partial` | `****5678` | Show last N characters |

### Function Configuration

**`redact`** — No configuration needed. Replaces all non-null values with `***`.

**`hash`** — Salted SHA-256 for consistent pseudonymization.

| Config Key | Type | Default | Description |
|-----------|------|---------|-------------|
| `hash_length` | int | 16 | Output hex length (1-64) |
| `hash_salt` | string | (system salt) | Per-policy salt override |

The same input always produces the same hash (with the same salt), so hashed values can be used for joins and aggregations without exposing the original data. The system-wide salt is set via the `MASKING_HASH_SALT` environment variable.

**`nullify`** — No configuration needed. Replaces all values (including non-null) with `null`.

**`partial`** — Shows the last N characters, masks the rest.

| Config Key | Type | Default | Description |
|-----------|------|---------|-------------|
| `show_last` | int | 4 | Number of trailing characters to show (0-100) |
| `mask_char` | string | `*` | Character used for masking |

**Examples:**
- `partial` with `show_last: 4`: `555-123-4567` &rarr; `********4567`
- `partial` with `show_last: 4, mask_char: X`: `555-123-4567` &rarr; `XXXXXXXX4567`

### Priority Resolution

When multiple masking policies match the same table, the highest-priority policy wins **per column**. This allows different columns to be masked by different policies.

### Example: Mask Email and SSN for Non-Admin Users

```bash
curl -X POST http://localhost:8000/data-policies \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "mask-pii-columns",
    "description": "Redact email and partially mask SSN for all users",
    "policy_type": "masking",
    "catalog_pattern": "*",
    "namespace_pattern": "*",
    "table_pattern": "customers",
    "priority": 100,
    "is_enabled": true,
    "masking_columns": ["email", "ssn"],
    "masking_function": "partial",
    "masking_config": { "show_last": 4 }
  }'
```

Result: `email` shows `**********@example.com` and `ssn` shows `*****6789`.

### Example: Hash Employee IDs for Analytics

```bash
curl -X POST http://localhost:8000/data-policies \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "hash-employee-ids",
    "description": "Pseudonymize employee IDs for analytics team",
    "policy_type": "masking",
    "catalog_pattern": "hr",
    "namespace_pattern": "*",
    "table_pattern": "*",
    "priority": 50,
    "is_enabled": true,
    "group_ids": ["<analytics-group-uuid>"],
    "masking_columns": ["employee_id", "manager_id"],
    "masking_function": "hash",
    "masking_config": { "hash_length": 16 }
  }'
```

The analytics team sees consistent hashed IDs (`a1b2c3d4e5f67890`) that can still be joined across tables, but the real employee IDs are never exposed.

## Row-Level Filtering

Row filter policies restrict which rows a user can see by injecting WHERE clauses before query execution. The user's query is wrapped in a subquery with the filter expression applied.

### How It Works

1. Admin creates a row filter policy with a SQL WHERE expression
2. At query time, Shield evaluates policies and returns filter directives
3. The query engine wraps each matching table reference in a subquery:

```sql
-- Original query
SELECT * FROM sales.orders.transactions

-- After row filter applied
SELECT * FROM (SELECT * FROM sales.orders.transactions WHERE region = 'us-east') AS __rf_0
```

### Variable Substitution

Filter expressions support dynamic variables that are replaced with the querying user's identity:

| Variable | Description | Example Output |
|----------|-------------|---------------|
| `${user.id}` | User's UUID | `'a1b2c3d4-...'` |
| `${user.email}` | User's email | `'alice@example.com'` |
| `${user.groups}` | User's group names as SQL IN-list | `('engineering','data-team')` |

Variables are SQL-escaped to prevent injection (single quotes doubled, values wrapped in quotes).

### Priority Resolution

When multiple row filter policies match the same table, the **highest-priority policy wins** (only one filter expression per table). To combine conditions, use a single policy with `AND`/`OR` in the expression.

### Filter Expression Validation

Filter expressions are validated on creation and update. The following are blocked:

- Empty or whitespace-only expressions
- Expressions longer than 4000 characters
- Semicolons (`;`)
- SQL comments (`--` or `/*`)
- Dangerous SQL keywords: `DROP`, `CREATE`, `ALTER`, `DELETE`, `INSERT`, `UPDATE`, `EXEC`, `EXECUTE`, `GRANT`, `REVOKE`

### Column Reference Validation (CAT-95)

When an enabled `row_filter` or `masking` policy is created or updated through the
Python API (`/data-policies`), every column it references (row-filter identifiers
are extracted with DuckDB's SQL parser; `${user.*}` placeholders and subquery
internals are ignored) must exist in the current Iceberg schema of **every table
the policy's patterns match**. Otherwise the request fails with `400` naming the
missing column(s) and table(s). A stale reference would make every keyed (non-admin)
query on the table fail with `POLICY_ERROR`, while admin queries bypass policies and
look healthy. Disabling a policy, or edits that do not touch patterns, columns or the
expression, are never blocked. If the catalog cannot be read the call fails with `503`
rather than skipping validation. Validation does not run for policies created directly
against Shield (port 8818).

`GET /data-policies/health` (read-only, `shield:reader`) re-checks all enabled policies
against the current schemas (e.g. after a column drop or rename) and returns
`{"healthy", "policies_checked", "stale_policies": [{"policy_id", "name", "problems": {"cat.ns.table": ["missing_col"]}}]}`.

### Example: Users See Only Their Own Data

```bash
curl -X POST http://localhost:8000/data-policies \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "user-owned-rows-only",
    "description": "Users can only see rows they own",
    "policy_type": "row_filter",
    "catalog_pattern": "*",
    "namespace_pattern": "*",
    "table_pattern": "orders",
    "priority": 100,
    "is_enabled": true,
    "filter_expression": "owner_id = ${user.id}"
  }'
```

When user `a1b2c3d4` queries the orders table, the filter becomes `owner_id = 'a1b2c3d4'`.

### Example: Department-Based Row Access

```bash
curl -X POST http://localhost:8000/data-policies \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "dept-row-filter",
    "description": "Users see only rows for their department groups",
    "policy_type": "row_filter",
    "catalog_pattern": "hr",
    "namespace_pattern": "*",
    "table_pattern": "*",
    "priority": 50,
    "is_enabled": true,
    "filter_expression": "department IN ${user.groups}"
  }'
```

A user in groups `engineering` and `data-team` sees rows where `department IN ('engineering','data-team')`.

### Example: Region-Restricted Data

```bash
curl -X POST http://localhost:8000/data-policies \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "us-only-for-us-team",
    "description": "US team only sees US region data",
    "policy_type": "row_filter",
    "catalog_pattern": "sales",
    "namespace_pattern": "*",
    "table_pattern": "*",
    "priority": 75,
    "is_enabled": true,
    "group_ids": ["<us-team-group-uuid>"],
    "filter_expression": "region = '\''us'\'' AND active = true"
  }'
```

## Securing PII Data

Shield provides a layered approach to protecting personally identifiable information (PII):

### Strategy 1: Block Access to PII Tables

Use access policies to completely deny access to tables containing PII:

```bash
# Deny all users access to PII tables
curl -X POST http://localhost:8000/data-policies \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "deny-pii-tables",
    "policy_type": "access",
    "catalog_pattern": "*",
    "namespace_pattern": "*",
    "table_pattern": "pii_*",
    "effect": "deny",
    "priority": 100,
    "is_enabled": true
  }'
```

### Strategy 2: Mask PII Columns

Allow access to the table but mask sensitive columns:

```bash
# Redact PII columns for everyone
curl -X POST http://localhost:8000/data-policies \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "mask-customer-pii",
    "policy_type": "masking",
    "catalog_pattern": "*",
    "namespace_pattern": "*",
    "table_pattern": "customers",
    "priority": 100,
    "is_enabled": true,
    "masking_columns": ["email", "phone", "ssn", "address"],
    "masking_function": "redact"
  }'
```

### Strategy 3: Partial Masking for Support Teams

Support teams may need partial visibility:

```bash
# Show last 4 digits of phone/SSN for support team
curl -X POST http://localhost:8000/data-policies \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "partial-mask-for-support",
    "policy_type": "masking",
    "catalog_pattern": "*",
    "namespace_pattern": "*",
    "table_pattern": "customers",
    "priority": 200,
    "is_enabled": true,
    "group_ids": ["<support-group-uuid>"],
    "masking_columns": ["phone", "ssn"],
    "masking_function": "partial",
    "masking_config": { "show_last": 4 }
  }'
```

Since priority 200 > 100, the support team gets partial masking on `phone` and `ssn` (overriding the full redaction), while `email` and `address` remain redacted by the lower-priority policy.

### Strategy 4: Row-Level Isolation for Multi-Tenant Data

Restrict users to see only data belonging to their organization:

```bash
# Tenant isolation - users see only their org's data
curl -X POST http://localhost:8000/data-policies \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "tenant-isolation",
    "policy_type": "row_filter",
    "catalog_pattern": "*",
    "namespace_pattern": "*",
    "table_pattern": "*",
    "priority": 100,
    "is_enabled": true,
    "filter_expression": "tenant_id = ${user.id}"
  }'
```

### Combining Strategies

Policies compose naturally. For a comprehensive PII protection setup:

1. **Access deny** (priority 100): Block all users from raw PII tables (`pii_*`)
2. **Access allow** (priority 200): Allow the compliance team access to PII tables
3. **Masking** (priority 100): Redact SSN, hash email across all `customers` tables
4. **Masking** (priority 200): Partial mask for the support team (overrides redaction on specific columns)
5. **Row filter** (priority 100): Users see only their own department's records

## Admin API

All endpoints are accessible through the Python API proxy at `/data-policies`, which requires `super_admin` access and the `data_policies` feature flag to be enabled.

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/data-policies` | List all policies |
| `POST` | `/data-policies` | Create a policy |
| `GET` | `/data-policies/{id}` | Get policy details |
| `PUT` | `/data-policies/{id}` | Update a policy |
| `DELETE` | `/data-policies/{id}` | Delete a policy |
| `GET` | `/data-policies/audit` | Query audit log |
| `GET` | `/data-policies/health` | List policies whose column references no longer match the table schema |
| `POST` | `/data-policies/cache/invalidate` | Clear all Shield caches |

Shield also exposes its own REST API directly on port 8818 (same endpoints without the `/data-policies` prefix).

### Audit Log

Every policy evaluation is logged with the user, table, decision, matched policy, and client IP.

```bash
# All recent evaluations
curl http://localhost:8000/data-policies/audit \
  -H "Authorization: Bearer $TOKEN"

# Filter by user
curl "http://localhost:8000/data-policies/audit?user_id=<uuid>&limit=50" \
  -H "Authorization: Bearer $TOKEN"

# Filter by table
curl "http://localhost:8000/data-policies/audit?table=baseball.mlb.batting" \
  -H "Authorization: Bearer $TOKEN"
```

## UI

The Data Policies admin page is at **Settings > Data Policies** (accessible to super admins).

### Policies Tab

- Create policies with type selector: **Access**, **Masking**, or **Row Filter**
- Configure resource patterns (catalog, namespace, table) with wildcard support
- Assign principals (groups or everyone)
- Masking policies: select columns, choose masking function, configure options
- Row filter policies: enter SQL WHERE expression with variable documentation
- Toggle policies enabled/disabled
- Policy type cannot be changed after creation (delete and recreate)

### Audit Log Tab

- Filterable table of recent policy evaluations
- Filter by user ID or table identifier
- Shows timestamp, user, table, decision (allow/deny badge), matched policy, IP address, reason

### Cache Management

Click "Clear Cache" in the header to invalidate all in-memory caches. Useful after bulk policy changes. The cache auto-expires after 5 minutes (configurable via `CACHE_TTL`).

## Database Schema

Tables are created by `docker/supabase/init/14-data-policies-schema.sql`:

| Table | Purpose |
|-------|---------|
| `data_policies` | Policy definitions with patterns, effects, masking config, filter expressions |
| `policy_principals` | User/group assignments per policy |
| `policy_audit_log` | Evaluation audit trail |

Database-level constraints ensure masking policies have valid columns/functions, and row filter policies have non-empty filter expressions.

## Docker

Shield runs as a container in `docker-compose.system.yml`:

```bash
# Start Shield with other system services
docker compose -f docker-compose.system.yml up shield -d

# Check health
curl http://localhost:8818/health
```

The health endpoint pings the database and returns:
```json
{"status": "healthy", "database": "connected"}
```

## Caching

Shield maintains three separate in-memory LRU caches:

| Cache | Stores | Key |
|-------|--------|-----|
| Access | Allow/deny result per table | `userID|groups|tableID` |
| Masking | Column masking directives per table | `userID|groups|tableID` |
| Row Filter | WHERE clause directives per table | `userID|groups|tableID` |

- **TTL**: 5 minutes (configurable via `CACHE_TTL`)
- **Max entries**: 10,000 per cache
- **Eviction**: Expired entries purged first, then random eviction
- **Invalidation**: All caches cleared on policy create/update/delete, or via `/cache/invalidate`

## Known Limitations

- **Rust Flight server**: Group-based policies are not fully enforced because user group resolution is not yet implemented in the Rust path. The Python API path fully supports group-based policies.
- **Row filter variables**: `${user.email}` and `${user.groups}` require the Python API path. The Rust path passes empty values for these fields.
- **Pattern matching**: Only trailing wildcards (`prefix*`) are supported. Mid-string or leading wildcards are not.
- **Policy type immutability**: `policy_type` cannot be changed after creation. Delete and recreate the policy instead.

## Troubleshooting

### Shield not responding

```bash
# Check if Shield container is running
docker ps | grep shield

# Check Shield logs
docker logs catalyst-shield

# Verify database connectivity
curl http://localhost:8818/health
```

### Policies not being enforced

1. Verify the `data_policies` feature flag is enabled
2. Check that the policy's `is_enabled` field is `true`
3. Verify the user/group is assigned as a principal (or leave empty for everyone)
4. Check pattern matching — use `*` for wildcard
5. For masking: ensure the column names in the policy match the actual column names in the table (case-insensitive)
6. For row filters: check that the `filter_expression` is valid SQL and uses correct column names
7. Review the audit log for evaluation details

### Cache issues

If policy changes aren't taking effect immediately:

```bash
curl -X POST http://localhost:8000/data-policies/cache/invalidate \
  -H "Authorization: Bearer $TOKEN"
```

Or click "Clear Cache" in the Data Policies settings page. The cache auto-expires after 5 minutes.

### Masking not applied

1. Verify the masking policy's `masking_columns` list matches actual column names
2. Check that the `masking_function` is valid (`redact`, `hash`, `nullify`, `partial`)
3. Remember that super admins bypass all masking
4. Column matching is case-insensitive

### Row filters not working

1. Verify the `filter_expression` is syntactically valid SQL
2. Check that variables (`${user.id}`, etc.) resolve correctly in the audit log
3. Ensure the expression references columns that exist in the target table
4. Remember that only the highest-priority row filter policy applies per table
