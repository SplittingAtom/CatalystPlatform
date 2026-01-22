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
| **Editor** | Create and modify | Ingestion, wrangling, notebook, create tables |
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
- `POST /notebook/*` - Notebook execution
- `GET/POST /jupyter/*` - JupyterLab notebook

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
