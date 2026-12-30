# Authentication & Authorization

Catalyst uses self-hosted Supabase for authentication with Group-Based Access Control (GBAC).

## Architecture

```
┌──────────────────────────────────────────────────────────────┐
│                     Frontend (UI)                            │
│              Supabase JS Client + Auth Context               │
└──────────────────────────────────────────────────────────────┘
                           │
                           ▼
┌──────────────────────────────────────────────────────────────┐
│                   Supabase GoTrue                            │
│                   Port: 9999                                 │
│             Email/Password Authentication                    │
└──────────────────────────────────────────────────────────────┘
                           │
                           ▼
┌──────────────────────────────────────────────────────────────┐
│                    Backend (API)                             │
│       JWT Validation + GBAC Permission Resolution            │
└──────────────────────────────────────────────────────────────┘
                           │
                           ▼
┌──────────────────────────────────────────────────────────────┐
│                  PostgreSQL Database                         │
│     users, groups, roles, role_permissions, group_permissions│
└──────────────────────────────────────────────────────────────┘
```

## Group-Based Access Control (GBAC)

Catalyst uses a flexible permission model where users inherit permissions through **group membership**. Groups can be assigned a role, and members automatically inherit that role's permissions.

### Permission Resolution

Effective permissions are calculated from three sources (maximum wins):

1. **User's direct role** (deprecated, for backward compatibility)
2. **Group roles** - Primary mechanism. Each group can have an assigned role.
3. **Group override permissions** - Per-module overrides that extend the base role.

```
                    ┌─────────────────┐
                    │     User        │
                    └────────┬────────┘
                             │
         ┌───────────────────┼───────────────────┐
         ▼                   ▼                   ▼
┌─────────────────┐ ┌─────────────────┐ ┌─────────────────┐
│  User's Direct  │ │  Group Roles    │ │ Group Overrides │
│  Role (legacy)  │ │  (primary)      │ │ (extensions)    │
└────────┬────────┘ └────────┬────────┘ └────────┬────────┘
         │                   │                   │
         └───────────────────┼───────────────────┘
                             ▼
                    ┌─────────────────┐
                    │  MAX() of all   │
                    │  access levels  │
                    └─────────────────┘
```

**Example:** A user belongs to two groups:
- "Data Engineers" group (assigned "Data Engineer" role with `ingestion:contributor`)
- "Log Auditors" group (assigned "Viewer" role + `logs:reader` override)

The user's effective permissions are the maximum of all sources, so they get:
- `ingestion:contributor` from the Data Engineers group role
- `logs:reader` from the Log Auditors group override
- Plus all other permissions from both group roles

### Access Levels

| Level | Value | Description |
|-------|-------|-------------|
| `none` | 0 | No access |
| `reader` | 1 | Read-only access |
| `contributor` | 2 | Full read/write access |

### Modules

| Module | Description |
|--------|-------------|
| `catalog` | Browse namespaces and tables |
| `ingestion` | Import and ingest data |
| `query` | Execute SQL queries |
| `logs` | View application logs |
| `scheduler` | Scheduled job management |
| `configurations` | System configuration |
| `user_management` | User and group administration |
| `directory` | Read-only lookup of people and groups, for service accounts only ([contract](external-integration/service-directory.md)) |

## Roles

Roles define a base set of permissions for all modules. Catalyst includes these seed roles:

| Role | Description | Key Permissions |
|------|-------------|-----------------|
| **Data Engineer** | Build and maintain data pipelines | catalog, ingestion, query, scheduler, configurations: contributor; logs: reader |
| **Business Analyst** | Run queries and explore data | catalog, query: reader |
| **Data Scientist** | Data exploration and transformation | ingestion, query: contributor; catalog: reader |
| **Viewer** | Read-only access | catalog, query: reader |

## Default Groups

Catalyst creates these default groups on installation:

### Core Groups (Role-based)

| Group | Assigned Role | Description |
|-------|---------------|-------------|
| **Platform Administrators** | None (super admin) | Full datalake access. Members should have `is_super_admin=true`. |
| **Data Engineers** | Data Engineer | Build and maintain data pipelines, manage catalog and ingestion. |
| **Business Analysts** | Business Analyst | Create dashboards, run queries, and explore data. |
| **Data Scientists** | Data Scientist | Data exploration, transformation, and analysis. |
| **Viewers** | Viewer | Read-only access. Default group for new users. |

### Specialized Groups (Role + Overrides)

These groups use a base role (typically Viewer) plus permission overrides for specific use cases:

| Group | Base Role | Override Permissions | Use Case |
|-------|-----------|---------------------|----------|
| **Scheduler Operators** | Viewer | `scheduler:contributor` | Operations team managing scheduled jobs |
| **Log Auditors** | Viewer | `logs:reader` | Compliance and audit team |
| **Config Managers** | Viewer | `configurations:contributor` | Platform configuration team |
| **Ingestion Operators** | Viewer | `ingestion:contributor` | Data loading team for batch operations |

## Module Permissions

Endpoint access is controlled by module-level permissions. Each endpoint requires a minimum access level on its module.

### Public (No Auth Required)
- `GET /health` - Health check
- `GET /info` - Datalake info
- `GET /auth/status` - Auth configuration

### Neutron Catalog Module (catalog)
| Access | Endpoints |
|--------|-----------|
| `reader` | `GET /namespaces`, `GET /tables/*`, `GET /catalog/*`, `GET /maintenance/*`, `GET /data/{catalog}/{ns}/{tbl}/schema`, and where tables are stored: `GET /storage/status`, `/storage/buckets`, `/storage/buckets/{id}`, `/storage/resolve`, `/storage/tier/{tier}` |
| `contributor` | `POST /namespaces`; `POST`, `PUT`, `PATCH` and `DELETE /tables/*` (schema changes, rollback, deleting and overwriting rows included); `POST /catalog/health/*`; `POST /maintenance/*` |

### Query Module (query)
| Access | Endpoints |
|--------|-----------|
| `reader` | `GET /query/*`, `POST /query/*`, `GET /data/*`, `POST /data/*` |

### Ingestion Module (ingestion)
| Access | Endpoints |
|--------|-----------|
| `reader` | `POST /ingest/preview`, `POST /ingest/bulk/preview`, `POST /ingest/api/preview`, `GET /ingest/server/allowed-paths` |
| `contributor` | `POST /ingest/{ns}/{tbl}/*`, `POST /ingest/bulk`, `POST /ingest/bulk/merge`, `POST /ingest/server/*` (its preview reads files on the server) |

### Logs Module (logs)
| Access | Endpoints |
|--------|-----------|
| any signed-in caller | `POST /logs/workload` (pages report what their user does), `GET /storage` and `GET /storage/breakdown` (sizes, for the page header) |
| `reader` | `GET /logs`, `GET /logs/workload`, `GET /audit/*` |

### Scheduler Module (scheduler)
| Access | Endpoints |
|--------|-----------|
| `reader` | `GET /scheduler/*` |
| `contributor` | `POST /scheduler/*`, `PUT /scheduler/*`, `DELETE /scheduler/*` |

### Configurations Module (configurations)
| Access | Endpoints |
|--------|-----------|
| any signed-in caller | `GET /config/v2/flags/{key}` (one flag by name; pages use it to decide what to show) |
| `reader` | every other `GET /config/*`; `GET /health-monitor/*`, `GET /databases/status`, `GET /reactors`, `GET /reactors/{id}`; the storage reads not listed under catalog (browsing a bucket, its history, overrides, logs and unstructured config) |
| `contributor` | `POST`, `PUT` and `DELETE /config/*`, feature flags included; changing or running a health monitor; every change under `/storage/*`, connection tests and Iceberg scans included |
| super admin | `/databases/{id}/*`: list, create, restore and delete backups |
| super admin | creating, changing, toggling or deleting a flag that switches a security control: `auth_enabled`, `dev_super_admin_bypass`, `data_policies`, `query_engine_gbac_enforced`, `route_permissions_enforced`, `mcp_sign_in_enabled`, `web_sign_in_enabled`, `mcp_dynamic_registration_enabled` |

Stored secrets are never returned: the value of an item marked secret is masked in the item, its history, its versions and the audit log, and `GET /config/env` masks passwords, keys, tokens and connection URIs.

### Turning on the newer route guards (CAT-371)

The guards on `/tables`, `/namespaces`, `/catalog`, `/maintenance`, `/ingest`, `/storage`, `/audit`,
`/health-monitor`, `/databases`, `GET /reactors`, `GET /reactors/{id}` and `GET /data/.../schema` were
added to routes that were already in use. They have two modes:

- **log only**: a request the guard denies is let through, logged and counted;
- **enforce**: it gets a 403, like any other guard.

The flag `route_permissions_enforced` chooses (on = enforce). Fresh installs have it on. On an existing
install, `docker/supabase/migrations/add_route_permissions_flag.sql` adds it switched off, and a missing
flag also means log only. If the flag has never been read since the process started, the guards enforce.
`ROUTE_PERMISSIONS=audit|enforce` on the API overrides the flag; any other value enforces.

To switch an existing install over:

1. Apply the migration and roll out the API.
2. Let it run long enough to include every scheduled job, then look for `Route permission would be denied`
   in the API log. Each line names the principal, whether it is a user or a service account, the access it
   lacks and the route. `catalyst_route_permission_would_deny_total{module,level}` counts them.
3. Grant each legitimate caller what it lacks, and repeat until nothing new appears.
4. Turn the flag on (super admin). It takes effect within five seconds. Turning it off goes back to log only.

Until step 4 any signed-in caller can still use these routes, database restore included. A caller without a
credential, on a module whose policy is `no_auth`, is refused anything but reads in both modes.

### Single Sign-On (Microsoft Entra ID)

Catalyst and Foundry can sign people in with Microsoft Entra ID over OpenID Connect, beside
password sign-in. The API runs the authorization-code flow (PKCE, `state`, `nonce`), validates the
Entra ID token against the tenant-pinned issuer, maps Entra **app roles** to GBAC groups, and then
creates an ordinary GoTrue session, so every service that accepts Catalyst tokens accepts SSO users
unchanged.

- Identity is keyed on Entra `oid`, never email. An existing account is linked only with a password
  sign-in by its owner or an admin's **Expect SSO link**.
- Mappings only manage memberships they created (`user_groups.added_via = 'idp:<provider>'`). They
  never grant super admin, Platform Administrators, or user-management rights.
- People created through SSO have no Catalyst password. The setup super admin
  (`users.setup_super_admin`) is a permanent password-only break-glass account.
- SSO sessions are capped at 12 hours by default; `SSO_ENABLED=false` is the kill switch.

Setup: [sso-entra-setup.md](sso-entra-setup.md). Design: [specs/entra-sso-oidc.md](specs/entra-sso-oidc.md).

## User Management Module (user_management)
| Access | Endpoints |
|--------|-----------|
| `contributor` | `GET /users/*`, `POST /users/*`, `PUT /users/*`, `DELETE /users/*`, `GET /groups/*`, `POST /groups/*`, `PUT /groups/*`, `DELETE /groups/*`, `GET /roles/*`, `POST /roles/*`, `PUT /roles/*`, `DELETE /roles/*`, `GET /service-accounts/*`, `POST /service-accounts/*` |

### Service Directory Module (directory)
| Access | Endpoints |
|--------|-----------|
| `reader` | `GET /auth/directory/*`, for service accounts only |

The module has no other action, and no seeded role or group holds it. See [the contract](external-integration/service-directory.md).

**Note:** Super admins have `contributor` access to all modules.

## Setup

### 1. Start Supabase Services

```bash
cd /home/ansible/projects/explorer/docker
docker-compose -f docker-compose.supabase.yml up -d
```

### 2. Verify Services

```bash
# Check PostgreSQL
docker logs supabase-db

# Check GoTrue (Auth)
docker logs supabase-auth

# Check PostgREST
docker logs supabase-rest
```

### 3. Access Points

- **Auth API**: http://192.168.1.18:9999
- **REST API**: http://192.168.1.18:3002
- **PostgreSQL**: 192.168.1.18:5432

## First User Setup

1. Navigate to the login page: http://192.168.1.18:3000/login
2. Click "Sign Up" tab
3. Enter email and password
4. The first user is automatically granted **super admin** status

## User Management

The Admin page (http://192.168.1.18:3000/admin) provides four tabs for managing access control:

### Users Tab
- **Add User**: Create new users with optional group assignments
- **Edit User**: Change display name, groups, and status
- **Super Admin**: Grant/revoke super admin privileges
- **Note**: Users cannot modify their own super admin status

### Groups Tab
- **Create Group**: Define a new group with optional role assignment
- **Assign Role**: Select a role to assign to the group (members inherit permissions)
- **Override Permissions**: Add per-module permission overrides
- **Manage Members**: Add/remove users from groups
- **IdP-Managed Groups**: Groups synced from identity providers show a badge and cannot have membership modified locally

### Roles Tab
- **View Roles**: See all available roles and their permissions
- **Create Role**: Define custom roles with specific module permissions
- **Edit Role**: Modify role permissions (affects all groups using this role)

### Service Accounts Tab
- **Create Service Account**: Generate API keys for automation
- **Manage Permissions**: Configure service account access levels
- **Rotate Keys**: Generate new API keys for security

## Configuration

### Environment Variables

#### Backend (.env or environment)
```bash
JWT_SECRET=your-super-secret-jwt-token-with-at-least-32-characters-long
SUPABASE_URL=http://192.168.1.18:9999
SUPABASE_REST_URL=http://192.168.1.18:3002
POSTGRES_URL=postgresql://postgres:your-password@192.168.1.18:5432/postgres
```

#### Frontend (ui/.env.local)
```bash
NEXT_PUBLIC_API_URL=http://192.168.1.18:8000
NEXT_PUBLIC_SUPABASE_URL=http://192.168.1.18:9999
NEXT_PUBLIC_SUPABASE_ANON_KEY=your-super-secret-jwt-token-with-at-least-32-characters-long
```

## Database Schema

### users Table
```sql
CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    supabase_id UUID UNIQUE,           -- Link to Supabase auth
    email VARCHAR(255) NOT NULL UNIQUE,
    display_name VARCHAR(255),
    role_id UUID REFERENCES roles(id), -- Direct role (deprecated)
    is_active BOOLEAN DEFAULT TRUE,
    is_super_admin BOOLEAN DEFAULT FALSE,
    last_login_at TIMESTAMPTZ,
    idp_id VARCHAR(255),               -- External IdP identifier (for SCIM)
    idp_source VARCHAR(100),           -- Source IdP name
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);
```

### groups Table
```sql
CREATE TABLE groups (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL UNIQUE,
    description TEXT,
    role_id UUID REFERENCES roles(id), -- Assigned role (members inherit)
    idp_id VARCHAR(255),               -- External IdP identifier (for SCIM)
    idp_source VARCHAR(100),           -- Source IdP name
    is_idp_managed BOOLEAN DEFAULT FALSE, -- If TRUE, membership managed by IdP
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);
```

### roles Table
```sql
CREATE TABLE roles (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL UNIQUE,
    description TEXT,
    is_default BOOLEAN DEFAULT FALSE,  -- Default role for new users
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);
```

### role_permissions Table
```sql
CREATE TABLE role_permissions (
    id SERIAL PRIMARY KEY,
    role_id UUID NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    module module_type NOT NULL,       -- Enum: catalog, ingestion, etc.
    access access_level NOT NULL,      -- Enum: none, reader, contributor
    UNIQUE(role_id, module)
);
```

### group_permissions Table (Overrides)
```sql
CREATE TABLE group_permissions (
    id SERIAL PRIMARY KEY,
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    module module_type NOT NULL,
    access access_level NOT NULL,
    UNIQUE(group_id, module)
);
```

### user_groups Table
```sql
CREATE TABLE user_groups (
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    PRIMARY KEY(user_id, group_id)
);
```

### auth_audit_log Table
```sql
CREATE TABLE auth_audit_log (
    id SERIAL PRIMARY KEY,
    event_type VARCHAR(50) NOT NULL,   -- login_success, group_role_assigned, etc.
    user_id UUID REFERENCES users(id),
    service_account_id UUID REFERENCES service_accounts(id),
    ip_address VARCHAR(45),
    user_agent TEXT,
    details JSONB,
    created_at TIMESTAMPTZ DEFAULT NOW()
);
```

## Group API

Manage groups programmatically via the Groups API. Requires `user_management:contributor` access.

### List Groups

```bash
GET /groups
```

**Response:**
```json
{
  "groups": [
    {
      "id": "uuid",
      "name": "Data Engineers",
      "description": "Build and maintain data pipelines",
      "role_id": "uuid",
      "role_name": "Data Engineer",
      "created_at": "2026-01-20T10:00:00Z"
    }
  ],
  "total": 10
}
```

### Get Group Details

```bash
GET /groups/{group_id}
```

**Response:**
```json
{
  "id": "uuid",
  "name": "Data Engineers",
  "description": "Build and maintain data pipelines",
  "role_id": "uuid",
  "role": {
    "id": "uuid",
    "name": "Data Engineer",
    "permissions": [...]
  },
  "permissions": [],
  "members": [
    {"id": "uuid", "email": "user@example.com", "display_name": "User"}
  ],
  "is_idp_managed": false,
  "idp_source": null,
  "created_at": "2026-01-20T10:00:00Z",
  "updated_at": "2026-01-25T14:30:00Z"
}
```

### Create Group

```bash
POST /groups
```

**Request:**
```json
{
  "name": "My Team",
  "description": "Team description",
  "role_id": "uuid",
  "permissions": [
    {"module": "scheduler", "access": "contributor"}
  ],
  "user_ids": ["uuid1", "uuid2"]
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| name | string | Yes | Unique group name (2-100 chars) |
| description | string | No | Group description |
| role_id | UUID | No | Role to assign (members inherit permissions) |
| permissions | array | No | Override permissions (extend role) |
| user_ids | array | No | Initial member user IDs |

### Update Group

```bash
PUT /groups/{group_id}
```

**Request:**
```json
{
  "name": "Updated Name",
  "role_id": "new-role-uuid",
  "permissions": [
    {"module": "logs", "access": "reader"}
  ]
}
```

To remove a role assignment, set `role_id` to `null`:
```json
{
  "role_id": null
}
```

### Delete Group

```bash
DELETE /groups/{group_id}
```

Users are removed from the group but not deleted.

### Add/Remove Members

```bash
# Add member
POST /groups/{group_id}/members/{user_id}

# Remove member
DELETE /groups/{group_id}/members/{user_id}
```

### IdP-Managed Groups

Groups synced from identity providers (e.g., Azure AD, Okta) have:

| Field | Description |
|-------|-------------|
| `is_idp_managed` | `true` if managed by IdP |
| `idp_source` | IdP name (e.g., "azure_ad", "okta") |
| `idp_id` | External identifier for SCIM sync |

**Warning:** Modifying membership of IdP-managed groups will log a warning. Changes may be overwritten on the next IdP sync.

---

## Troubleshooting

### "Not authenticated" Error
1. Verify you're logged in
2. Check browser console for auth errors
3. Clear browser storage and log in again

### "Requires X role" Error
Your user doesn't have sufficient permissions. Ask an administrator to add you to an appropriate group, or request specific permission overrides.

### Supabase Services Not Starting
```bash
# Check logs
docker-compose -f docker-compose.supabase.yml logs

# Restart services
docker-compose -f docker-compose.supabase.yml restart

# Reset (warning: clears data)
docker-compose -f docker-compose.supabase.yml down -v
docker-compose -f docker-compose.supabase.yml up -d
```

### User Profile Not Loading
1. Verify PostgREST is running: `curl http://192.168.1.18:3002/`
2. Check that user_profiles table exists
3. Verify JWT_SECRET matches between services

## Endpoint Security (Per-Module Authentication)

Catalyst allows administrators to configure authentication requirements on a per-module basis. This enables scenarios where some API modules are publicly accessible while others require authentication.

### How It Works

When the `auth_enabled` feature flag is enabled, each API module can be configured with one of two authentication modes:

| Mode | Description |
|------|-------------|
| **Key-based Authentication** (`key_auth`) | Requires valid JWT token or API key. Default for all modules. |
| **No Authentication** (`no_auth`) | Publicly accessible. Requests get read-only access to that module only. |

### Available Modules

| Module | Description | Can be Public? |
|--------|-------------|----------------|
| `catalog` | Neutron — Browse and manage Iceberg catalog | Yes |
| `ingestion` | Import data files | Yes |
| `query` | Execute SQL queries | Yes |
| `logs` | View application logs | Yes |
| `scheduler` | Scheduled jobs | Yes |
| `gists` | Code snippets | Yes |
| `configurations` | System settings | **No (Protected)** |
| `user_management` | User administration | **No (Protected)** |

**Protected modules** cannot be set to `no_auth` to prevent accidental exposure of critical features.

### Public Access Behavior

When a module is configured for public access (`no_auth`):

1. Requests to that module don't require authentication
2. The request gets a limited anonymous user with:
   - **Read-only access** to the specific module
   - **No access** to other modules
   - Email: `public@catalyst.local`

This means public users can view data but cannot modify it.

### Managing Endpoint Policies

**Via UI:**
1. Navigate to **Configurations** → **Security** tab
2. Use the dropdown for each module to toggle between authentication modes
3. Protected modules show a lock icon and cannot be changed

**Via API:**
```bash
# List all policies
curl http://localhost:8000/endpoint-security/policies

# Update a module's policy
curl -X PUT http://localhost:8000/endpoint-security/policies/catalog \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <token>" \
  -d '{"auth_mode": "no_auth", "reason": "Enable public catalog browsing"}'

# Bulk update multiple modules
curl -X POST http://localhost:8000/endpoint-security/bulk-update \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <token>" \
  -d '{
    "updates": [["catalog", "no_auth"], ["query", "no_auth"]],
    "reason": "Enable public data access"
  }'
```

### Audit Trail

All policy changes are recorded in the audit log with:
- Who made the change
- When it was made
- Previous and new authentication modes
- Optional reason for the change

View the audit log via API:
```bash
curl "http://localhost:8000/endpoint-security/audit?limit=50"
```

### Cache Behavior

Policy changes take effect within 30 seconds across all API workers. Each worker maintains its own cache with a 30-second TTL.

---

## API Keys

Catalyst supports two types of API keys for programmatic access:

### Service Account Keys (Admin-managed)

Service account keys are created and managed by administrators for system integrations.

| Feature | Value |
|---------|-------|
| Prefix | `sk_live_` |
| Expiration | Optional (can be permanent) |
| Permissions | Configurable per service account |
| Super admin | Can be granted |
| Creation | Admin only via `/service-accounts` |

### Personal API Keys (Self-service)

Personal API keys allow users to create their own keys for automation and scripting.

| Feature | Value |
|---------|-------|
| Prefix | `pk_live_` |
| Max per user | 20 active keys |
| Max expiration | 30 days |
| Permissions | Inherits user's permissions |
| Super admin | **Never** (always `false`) |
| Excluded modules | `user_management` always excluded |
| Password change or administrator reset | All keys revoked; application keys (`ak_live_`) are kept |

**Security Controls:**
- Keys are bcrypt-hashed before storage
- Full key shown only once at creation/rotation
- Rate limited: 60 req/min, 1000 req/hour
- Audit logged: create, rotate, revoke, expire events

For full details on creating, rotating, and managing personal API keys, see [Personal API Keys Guide](./personal-api-keys.md).

### Using API Keys

Include the key in the `X-API-Key` header:

```bash
curl http://192.168.1.18:8000/tables \
  -H "X-API-Key: pk_live_xxxxxxxxxxxx"
```

Or for service accounts:

```bash
curl http://192.168.1.18:8000/tables \
  -H "X-API-Key: sk_live_xxxxxxxxxxxx"
```

---

## Rate Limiting

All API endpoints are rate limited using a sliding window algorithm. Rate limits are enforced per authenticated user (by user ID) or per IP address (for unauthenticated requests).

### Default Limits

| Limit | Value |
|-------|-------|
| Requests per minute | 300 |
| Requests per hour | 3000 |

### Response Headers

Every response includes rate limit information:

| Header | Description |
|--------|-------------|
| `X-RateLimit-Limit-Minute` | Configured limit per minute |
| `X-RateLimit-Limit-Hour` | Configured limit per hour |
| `X-RateLimit-Remaining-Minute` | Remaining requests this minute |
| `X-RateLimit-Remaining-Hour` | Remaining requests this hour |

### Rate Limit Exceeded (HTTP 429)

When rate limits are exceeded, the API returns:

```json
{
  "detail": "Rate limit exceeded. Please slow down.",
  "retry_after": 45
}
```

With headers:
- `Retry-After: 45` (seconds until reset)
- `X-RateLimit-Reset: 1706184000` (Unix timestamp)

### Excluded Endpoints

The following endpoints are never rate limited:

- `GET /health`, `GET /metrics`, `GET /docs`, `GET /openapi.json`, `GET /redoc`
- `GET /auth/status`, `GET /auth/sync`, `GET /auth/me`
- `GET /infrastructure/status`, `GET /infrastructure/stacks`, `GET /infrastructure/containers`
- `GET /config/v2/flags`
- All `OPTIONS` (CORS preflight) requests

### Implementation

Rate limits use Valkey (when available) for distributed enforcement across all API workers. When Valkey is unavailable, in-memory per-worker limits are used as a fallback.

See [Configuration - Rate Limiting](configuration.md#11-rate-limiting-configuration) for detailed configuration options.

---

## Progressive Account Lockout

Catalyst implements progressive account lockout to protect against brute-force login attacks. Failed login attempts are tracked per email address, and accounts are temporarily locked after repeated failures.

### Lockout Thresholds

| Consecutive Failures | Lockout Duration |
|---------------------|------------------|
| 5 | 1 minute |
| 10 | 5 minutes |
| 20 | 1 hour |

The highest matching threshold applies. For example, 12 consecutive failures triggers a 5-minute lockout.

### Login Rate Limits

In addition to global API rate limiting, login endpoints have their own stricter limits:

| Scope | Limit |
|-------|-------|
| Per email address | 5 requests/minute |
| Per IP address | 5 requests/minute |

### How It Works

1. **Failed login**: Failure count is incremented for the email address
2. **Threshold check**: If failures reach a threshold, a lock is set with the corresponding duration
3. **Subsequent attempts**: Return HTTP 429 with `Retry-After` header showing seconds remaining
4. **Successful login**: Resets failure count and clears any active lock

### Response on Lockout

```
HTTP/1.1 429 Too Many Requests
Retry-After: 300

{
  "detail": "Account temporarily locked due to repeated failed attempts."
}
```

### Distributed Tracking

Lockout state is tracked in Valkey when available (using atomic Lua scripts for consistency). When Valkey is unavailable, in-memory tracking is used per worker, with a cap of 10,000 entries and cleanup every 100 operations.

**Valkey keys:**
- `login_lockout:failures:<email>` - integer failure count (TTL: 1 hour)
- `login_lockout:lock:<email>` - presence indicates lock (TTL: lockout duration)

**Source:** `api/routes/auth.py`

---

## Data Policies (Shield)

When the Shield microservice is enabled, column masking and row filtering policies are enforced on queries executed via the Rust Flight data plane. This provides an additional layer of data security beyond GBAC module permissions.

### Column Masking

Policies can mask specific columns using one of four functions:
- **Redact**: Replace values with `"***"`
- **Hash**: SHA-256 hash with configurable length and salt
- **Nullify**: Replace values with NULL
- **Partial**: Show last N characters only

### Row-Level Filtering

Policies can restrict visible rows per user using SQL expressions with variable substitution:
- `${user.id}` - Current user's ID
- `${user.email}` - Current user's email
- `${user.groups}` - User's group IDs (as SQL IN list)

### Scope

Data policies are only enforced on queries routed through the **Rust Flight** backend (DataFusion). Queries via the DuckDB backend do not pass through Shield.

Super admins bypass all policy evaluation.

See [Architecture - Shield Microservice](architecture.md#shield-microservice) for implementation details and configuration.

## Edge attestation, query rate limits and masking salt (security hardening)

### Client IP and `X-Catalyst-Edge` (CAT-204)

Per-IP controls (login 5/min, introspection 600/min) key on the client IP.
`X-Forwarded-For` is honoured **only** when the request carries
`X-Catalyst-Edge: <secret>` equal to `EDGE_PROXY_SECRET`. Traefik stamps that
header on every public route through the `catalyst-edge-attest` Middleware
(`k8s/ingress/edge-attest-middleware.yaml.template`; `customRequestHeaders`
overwrites any client-sent value). Pods inside the cluster cannot know the
secret, so a Foundry workload cannot forge a client IP. With the secret unset,
XFF is never trusted. The right-most hop is used (Traefik appends the real
peer). rust-flight and mcp resolve the IP the same way and forward it to
`/auth/introspect` as a single hop together with the secret.

Provision with `scripts/ops/apply-edge-secret.sh` (owner, on compute1): creates
Secret `catalyst-edge-proxy` once and renders the Middleware. Apply it before
the Ingress objects, then restart api, duckdb-query, flight-rust, mcp and
foundry-mcp. Rotation: delete the Secret, re-run, restart.

### Query admission token and rate limiter: known limits (L3)

- The limiter in rust-flight is per pod and in memory. With N flight replicas a
  direct caller can reach N x the configured limit (20/min, 200/h). API-routed
  traffic is exempt through the admission token, so the API limiter is the
  effective cap for it. A shared (Valkey) limiter would remove the N factor.
- The admission token (`X-Catalyst-Query-Admitted`, HMAC over principal id and
  timestamp) is bound to neither a request nor a nonce. Anyone who captures one
  can replay it for the 60 s validity window and skip the flight limiter for
  that principal. It never leaves the cluster (the API does not forward a
  client-supplied value), so treat it as an internal credential.
- Requests without an introspected principal (auth disabled, deprecated
  `local_jwt` mode) are not limited.
- `QUERY_RATE_LIMIT_OVERRIDES` gives the benchmark principal a very high limit
  on the public flight endpoint: keep that credential private.

### Hash-mask salt (M3)

Hash masks are `sha256(salt || value)`. Set Secret `catalyst-masking-salt`
(`WITH_MASKING_SALT=1 scripts/ops/apply-edge-secret.sh`, then restart api,
duckdb-query, scheduler-worker, flight-rust). Until then the public default salt
is used and the api and flight log an ERROR and export
`catalyst_masking_default_salt_in_use 1` (alert on it). Changing the salt later
changes every hashed mask output, so joins and comparisons against earlier
results break; create it once.

### GoTrue posture (L5)

CAT-203 links an external identity to an existing user only if the provider
reports the email confirmed (`email_confirmed_at`). GoTrue sets that
automatically when autoconfirm is on, so keep `GOTRUE_MAILER_AUTOCONFIRM=false`
and signup disabled. The api warns at startup and `GET /auth/supabase/health`
returns a `posture` object (`autoconfirm`, `signup_disabled`, `warnings`).
