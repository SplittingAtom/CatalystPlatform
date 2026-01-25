# Authentication & Authorization

Catalyst uses self-hosted Supabase for authentication with Role-Based Access Control (RBAC).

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
│            JWT Validation + Role Checking                    │
└──────────────────────────────────────────────────────────────┘
                           │
                           ▼
┌──────────────────────────────────────────────────────────────┐
│                  PostgreSQL Database                         │
│          user_profiles table (role, is_active)               │
└──────────────────────────────────────────────────────────────┘
```

## Roles

| Role | Description | Permissions |
|------|-------------|-------------|
| **Admin** | Full access | All operations including user management and table deletion |
| **Editor** | Create and modify | Ingestion, wrangling, create tables |
| **Viewer** | Read-only | Query tables, view logs, browse namespaces |

## Endpoint Permissions

### Public (No Auth Required)
- `GET /health` - Health check
- `GET /info` - Platform info

### Viewer Role
- `GET /namespaces` - List namespaces
- `GET /tables` - List tables
- `GET /tables/{namespace}` - List tables in namespace
- `GET /tables/{namespace}/{table}/schema` - Get schema
- `GET /tables/{namespace}/{table}/metadata` - Get metadata
- `GET /tables/{namespace}/{table}/snapshots` - Get snapshots
- `POST /query/*` - All query operations
- `GET /query/*` - All query operations
- `GET /logs` - View logs

### Editor Role
- All Viewer permissions, plus:
- `POST /namespaces` - Create namespace
- `POST /tables` - Create table
- `POST /ingest/*` - All ingestion operations
- `POST /wrangle/*` - All wrangling operations
- `POST /polars/*` - All Polars wrangling operations

### Admin Role
- All Editor permissions, plus:
- `DELETE /tables/{namespace}/{table}` - Drop tables
- `GET /auth/users` - List all users
- `POST /auth/users` - Create new users
- `PUT /auth/users/{id}/role` - Change user roles
- `PUT /auth/users/{id}/status` - Enable/disable users
- `GET /logs/workload` - View workload audit logs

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
4. The first user is automatically granted the **admin** role

## User Management

Admins can manage users at http://192.168.1.18:3000/admin

- **Add User**: Click "Add User" and enter email/password
- **Change Role**: Select a new role from the dropdown
- **Disable Account**: Toggle the status switch
- **Note**: Admins cannot change their own role or disable their own account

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

### user_profiles Table
```sql
CREATE TABLE public.user_profiles (
    id UUID PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    display_name TEXT,
    role user_role NOT NULL DEFAULT 'viewer',
    is_active BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

### audit_log Table
```sql
CREATE TABLE public.audit_log (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID,
    action TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id TEXT,
    details JSONB,
    ip_address INET,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

## Troubleshooting

### "Not authenticated" Error
1. Verify you're logged in
2. Check browser console for auth errors
3. Clear browser storage and log in again

### "Requires X role" Error
Your user doesn't have sufficient permissions. Contact an admin to upgrade your role.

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
| `catalog` | Browse and manage data catalog | Yes |
| `ingestion` | Import data files | Yes |
| `wrangling` | Transform data with pipelines | Yes |
| `query` | Execute SQL queries | Yes |
| `bi` | Insights dashboards and charts | Yes |
| `logs` | View application logs | Yes |
| `scheduler` | Scheduled jobs | Yes |
| `functions` | Python functions | Yes |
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
| Max per user | 3 active keys |
| Max expiration | 30 days |
| Permissions | Inherits user's permissions |
| Super admin | **Never** (always `false`) |
| Excluded modules | `user_management` always excluded |
| Password change | All keys auto-revoked |

**Security Controls:**
- Keys are bcrypt-hashed before storage
- Full key shown only once at creation/rotation
- Rate limited: 60 req/min, 1000 req/hour
- Audit logged: create, rotate, revoke, expire events

See [Personal API Keys Guide](./personal-api-keys.md) for usage details.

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
