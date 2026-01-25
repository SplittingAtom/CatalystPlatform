# API Endpoint Authentication Specification

## Overview

This specification defines the implementation of per-module API endpoint authentication configuration for Catalyst. This feature allows administrators to configure authentication requirements at the module level, choosing between "No Authentication" (public access) or "Key-based Authentication" (API key required).

**Location**: System Configuration > Security > API Endpoint Security

## Problem Statement

Currently, Catalyst uses a global `auth_enabled` feature flag that applies the same authentication policy to all endpoints. This all-or-nothing approach doesn't accommodate common use cases:

- **Public read access**: Allow unauthenticated read access to the Catalog while requiring authentication for data modification
- **Open query endpoints**: Enable public SQL queries for embedded dashboards while protecting ingestion
- **Secure admin functions**: Require authentication for User Management and Configuration regardless of other settings

## Goals

1. **Granular control**: Configure authentication requirements per module
2. **Flexible policies**: Support "No Authentication" and "Key-based Authentication" modes
3. **Audit trail**: Log all policy changes for security compliance
4. **Backward compatibility**: Existing `auth_enabled` flag serves as master switch
5. **Clear UX**: Intuitive configuration interface in the Security tab

## Non-Goals

- OAuth/OIDC per-endpoint configuration (future enhancement)
- Rate limiting per-endpoint (handled by existing rate limit middleware)
- IP allowlisting (future enhancement)
- Custom authentication providers per endpoint

---

## Architecture

### Hierarchy of Authentication

```
┌─────────────────────────────────────────────────────────────┐
│                   Master Switch                             │
│              (auth_enabled feature flag)                    │
│                                                             │
│   OFF: All endpoints public (bypass all checks)             │
│   ON:  Apply per-module policies below                      │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│              Per-Module Authentication Policy               │
│                                                             │
│   For each module, choose:                                  │
│     • No Authentication (public)                            │
│     • Key-based Authentication (API key required)           │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│              Permission Guards (existing RBAC)              │
│                                                             │
│   After authentication, apply module permissions            │
│   (reader/contributor access levels)                        │
└─────────────────────────────────────────────────────────────┘
```

### Authentication Flow

```
Request
    │
    ▼
┌─────────────────────────────┐
│ Is auth_enabled = false?    │──── YES ──→ Grant ANONYMOUS_USER (full access)
└─────────────────────────────┘
    │ NO
    ▼
┌─────────────────────────────┐
│ Is endpoint in PUBLIC_ENDPOINTS? │── YES ──→ Continue without auth
└─────────────────────────────┘
    │ NO
    ▼
┌─────────────────────────────┐
│ Get module from endpoint    │
│ (map URL path to module)    │
└─────────────────────────────┘
    │
    ▼
┌─────────────────────────────┐
│ Get module's auth policy    │
└─────────────────────────────┘
    │
    ├─── Policy: NO_AUTH ──→ Grant ANONYMOUS_USER (module-scoped)
    │
    └─── Policy: KEY_AUTH ──→ Validate API key/JWT
                                    │
                                    ├── Valid ──→ Set request.state.user
                                    │
                                    └── Invalid ──→ 401 Unauthorized
```

---

## Data Model

### Database Schema

Add to `docker/supabase/init/01-catalyst-app-schema.sql`:

```sql
-- API Endpoint Authentication Policies
-- Defines authentication requirements per module
CREATE TABLE api_endpoint_policies (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    module VARCHAR(50) NOT NULL UNIQUE,
    auth_mode VARCHAR(20) NOT NULL DEFAULT 'key_auth',
    description TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    updated_by UUID REFERENCES users(id),
    CONSTRAINT valid_auth_mode CHECK (auth_mode IN ('no_auth', 'key_auth'))
);

-- Indexes
CREATE INDEX idx_api_endpoint_policies_module ON api_endpoint_policies(module);

-- Audit log for policy changes
CREATE TABLE api_endpoint_policy_audit (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    policy_id UUID REFERENCES api_endpoint_policies(id) ON DELETE SET NULL,
    module VARCHAR(50) NOT NULL,
    old_auth_mode VARCHAR(20),
    new_auth_mode VARCHAR(20) NOT NULL,
    changed_by UUID REFERENCES users(id),
    changed_at TIMESTAMPTZ DEFAULT NOW(),
    ip_address INET,
    user_agent TEXT
);

-- Helper function to get auth mode for a module
CREATE OR REPLACE FUNCTION get_module_auth_mode(p_module VARCHAR)
RETURNS VARCHAR AS $$
BEGIN
    RETURN COALESCE(
        (SELECT auth_mode FROM api_endpoint_policies WHERE module = p_module),
        'key_auth'  -- Default to key-based auth if not configured
    );
END;
$$ LANGUAGE plpgsql STABLE;

-- Seed default policies (all modules default to key-based auth)
INSERT INTO api_endpoint_policies (module, auth_mode, description) VALUES
    ('catalog', 'key_auth', 'Browse and manage Iceberg table metadata'),
    ('ingestion', 'key_auth', 'Load data into tables'),
    ('wrangling', 'key_auth', 'Transform and wrangle data'),
    ('query', 'key_auth', 'Execute SQL queries'),
    ('bi', 'key_auth', 'Insights dashboards and charts'),
    ('logs', 'key_auth', 'View system logs'),
    ('scheduler', 'key_auth', 'Job scheduling and execution'),
    ('functions', 'key_auth', 'Python functions and playground'),
    ('gists', 'key_auth', 'Code snippets and sharing'),
    ('configurations', 'key_auth', 'System configuration'),
    ('user_management', 'key_auth', 'User, role, and group management')
ON CONFLICT (module) DO NOTHING;
```

### Pydantic Models

Create `models/endpoint_security.py`:

```python
from datetime import datetime
from enum import Enum
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field


class AuthMode(str, Enum):
    """Authentication mode for an API endpoint/module."""
    NO_AUTH = "no_auth"
    KEY_AUTH = "key_auth"


class EndpointPolicy(BaseModel):
    """API endpoint authentication policy."""
    id: UUID
    module: str
    auth_mode: AuthMode
    description: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    updated_by: Optional[UUID] = None


class EndpointPolicyCreate(BaseModel):
    """Request to create an endpoint policy."""
    module: str = Field(..., pattern=r"^[a-z_]+$", max_length=50)
    auth_mode: AuthMode = AuthMode.KEY_AUTH
    description: Optional[str] = None


class EndpointPolicyUpdate(BaseModel):
    """Request to update an endpoint policy."""
    auth_mode: AuthMode
    description: Optional[str] = None


class EndpointPolicyAudit(BaseModel):
    """Audit log entry for policy changes."""
    id: UUID
    policy_id: Optional[UUID]
    module: str
    old_auth_mode: Optional[AuthMode]
    new_auth_mode: AuthMode
    changed_by: Optional[UUID]
    changed_at: datetime
    ip_address: Optional[str]
    user_agent: Optional[str]


class EndpointPolicySummary(BaseModel):
    """Summary of all endpoint policies for UI display."""
    policies: list[EndpointPolicy]
    master_auth_enabled: bool
```

### TypeScript Types

Create `ui/src/types/endpoint-security.ts`:

```typescript
export type AuthMode = 'no_auth' | 'key_auth';

export interface EndpointPolicy {
  id: string;
  module: string;
  auth_mode: AuthMode;
  description: string | null;
  created_at: string;
  updated_at: string;
  updated_by: string | null;
}

export interface EndpointPolicyUpdate {
  auth_mode: AuthMode;
  description?: string;
}

export interface EndpointPolicyAudit {
  id: string;
  policy_id: string | null;
  module: string;
  old_auth_mode: AuthMode | null;
  new_auth_mode: AuthMode;
  changed_by: string | null;
  changed_at: string;
  ip_address: string | null;
  user_agent: string | null;
}

export interface EndpointPolicySummary {
  policies: EndpointPolicy[];
  master_auth_enabled: boolean;
}

// Module display metadata
export const MODULE_METADATA: Record<string, { label: string; description: string; icon: string }> = {
  catalog: {
    label: 'Catalog',
    description: 'Browse and manage Iceberg table metadata',
    icon: 'Database',
  },
  ingestion: {
    label: 'Ingestion',
    description: 'Load data into tables',
    icon: 'Upload',
  },
  wrangling: {
    label: 'Wrangling',
    description: 'Transform and wrangle data',
    icon: 'Workflow',
  },
  query: {
    label: 'Query',
    description: 'Execute SQL queries',
    icon: 'Terminal',
  },
  bi: {
    label: 'Insights',
    description: 'Dashboards and charts',
    icon: 'BarChart3',
  },
  logs: {
    label: 'Logs',
    description: 'View system logs',
    icon: 'ScrollText',
  },
  scheduler: {
    label: 'Scheduler',
    description: 'Job scheduling and execution',
    icon: 'Clock',
  },
  functions: {
    label: 'Functions',
    description: 'Python functions and playground',
    icon: 'Code2',
  },
  gists: {
    label: 'Gists',
    description: 'Code snippets and sharing',
    icon: 'FileCode',
  },
  configurations: {
    label: 'Configurations',
    description: 'System configuration',
    icon: 'Settings',
  },
  user_management: {
    label: 'User Management',
    description: 'Users, roles, and groups',
    icon: 'Users',
  },
};
```

---

## API Endpoints

### Routes

Create `api/routes/endpoint_security.py`:

| Method | Endpoint | Description | Permission |
|--------|----------|-------------|------------|
| GET | `/endpoint-security/policies` | List all endpoint policies | Super Admin |
| GET | `/endpoint-security/policies/{module}` | Get policy for module | Super Admin |
| PUT | `/endpoint-security/policies/{module}` | Update policy for module | Super Admin |
| GET | `/endpoint-security/audit` | Get audit log | Super Admin |
| POST | `/endpoint-security/bulk-update` | Update multiple policies | Super Admin |

### API Response Examples

**GET /endpoint-security/policies**

```json
{
  "policies": [
    {
      "id": "550e8400-e29b-41d4-a716-446655440000",
      "module": "catalog",
      "auth_mode": "no_auth",
      "description": "Browse and manage Iceberg table metadata",
      "created_at": "2026-01-15T10:00:00Z",
      "updated_at": "2026-01-20T14:30:00Z",
      "updated_by": "user-uuid-here"
    },
    {
      "id": "550e8400-e29b-41d4-a716-446655440001",
      "module": "ingestion",
      "auth_mode": "key_auth",
      "description": "Load data into tables",
      "created_at": "2026-01-15T10:00:00Z",
      "updated_at": "2026-01-15T10:00:00Z",
      "updated_by": null
    }
  ],
  "master_auth_enabled": true
}
```

**PUT /endpoint-security/policies/catalog**

Request:
```json
{
  "auth_mode": "no_auth",
  "description": "Public catalog access"
}
```

Response:
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "module": "catalog",
  "auth_mode": "no_auth",
  "description": "Public catalog access",
  "created_at": "2026-01-15T10:00:00Z",
  "updated_at": "2026-01-25T09:15:00Z",
  "updated_by": "user-uuid-here"
}
```

**POST /endpoint-security/bulk-update**

Request:
```json
{
  "updates": [
    {"module": "catalog", "auth_mode": "no_auth"},
    {"module": "query", "auth_mode": "no_auth"},
    {"module": "bi", "auth_mode": "no_auth"}
  ]
}
```

Response:
```json
{
  "updated": 3,
  "policies": [...]
}
```

---

## Middleware Integration

### Endpoint to Module Mapping

Add to `api/middleware/auth.py`:

```python
# Map URL path prefixes to modules
ENDPOINT_MODULE_MAP: dict[str, str] = {
    "/namespaces": "catalog",
    "/tables": "catalog",
    "/data": "catalog",
    "/ingestion": "ingestion",
    "/upload": "ingestion",
    "/polars": "wrangling",
    "/wrangling": "wrangling",
    "/query": "query",
    "/bi": "bi",
    "/dashboards": "bi",
    "/charts": "bi",
    "/logs": "logs",
    "/scheduler": "scheduler",
    "/jobs": "scheduler",
    "/functions": "functions",
    "/gists": "gists",
    "/config": "configurations",
    "/feature-flags": "configurations",
    "/endpoint-security": "configurations",
    "/users": "user_management",
    "/roles": "user_management",
    "/groups": "user_management",
    "/service-accounts": "user_management",
    "/api-keys": "user_management",
}

def get_module_for_endpoint(path: str) -> str | None:
    """Map an endpoint path to its module."""
    for prefix, module in ENDPOINT_MODULE_MAP.items():
        if path.startswith(prefix):
            return module
    return None
```

### Modified Auth Dispatch

Modify `AuthMiddleware.__call__` in `api/middleware/auth.py`:

```python
async def __call__(self, scope, receive, send):
    if scope["type"] != "http":
        await self.app(scope, receive, send)
        return

    request = Request(scope, receive)
    path = request.url.path

    # 1. Master auth switch - if disabled, grant anonymous access
    if not is_auth_enabled():
        request.state.user = ANONYMOUS_USER
        await self.app(scope, receive, send)
        return

    # 2. Always-public endpoints (health, docs, etc.)
    if self._is_public_endpoint(path):
        await self.app(scope, receive, send)
        return

    # 3. Check per-module authentication policy
    module = get_module_for_endpoint(path)
    if module:
        auth_mode = self._get_module_auth_mode(module)
        if auth_mode == AuthMode.NO_AUTH:
            # Module allows unauthenticated access
            request.state.user = self._create_module_anonymous_user(module)
            await self.app(scope, receive, send)
            return

    # 4. Require authentication (key_auth mode)
    user = await self._authenticate_request(request)
    if not user:
        response = JSONResponse(
            status_code=401,
            content={"detail": "Authentication required"}
        )
        await response(scope, receive, send)
        return

    request.state.user = user
    await self.app(scope, receive, send)

def _get_module_auth_mode(self, module: str) -> AuthMode:
    """Get authentication mode for a module from database."""
    # Cache this with short TTL (30 seconds) for performance
    return self._policy_cache.get(module, AuthMode.KEY_AUTH)

def _create_module_anonymous_user(self, module: str) -> CurrentUser:
    """Create an anonymous user with reader access to the specific module."""
    return CurrentUser(
        id="anonymous",
        email="anonymous@catalyst.local",
        is_super_admin=False,
        role="anonymous",
        permissions={module: AccessLevel.READER},
        source="module_policy"
    )
```

### Policy Cache

```python
class EndpointPolicyCache:
    """In-memory cache for endpoint policies with short TTL."""

    def __init__(self, ttl_seconds: int = 30):
        self._cache: dict[str, tuple[AuthMode, float]] = {}
        self._ttl = ttl_seconds
        self._lock = asyncio.Lock()

    async def get(self, module: str, default: AuthMode = AuthMode.KEY_AUTH) -> AuthMode:
        """Get auth mode for module, refreshing from DB if stale."""
        now = time.time()

        if module in self._cache:
            mode, timestamp = self._cache[module]
            if now - timestamp < self._ttl:
                return mode

        # Refresh from database
        async with self._lock:
            mode = await self._fetch_from_db(module)
            self._cache[module] = (mode, now)
            return mode if mode else default

    def invalidate(self, module: str | None = None):
        """Invalidate cache for a module or all modules."""
        if module:
            self._cache.pop(module, None)
        else:
            self._cache.clear()
```

---

## UI Components

### Security Tab Content

Location: `ui/src/components/configurations/endpoint-security.tsx`

```tsx
interface EndpointSecurityProps {
  policies: EndpointPolicy[];
  masterAuthEnabled: boolean;
  onPolicyUpdate: (module: string, authMode: AuthMode) => Promise<void>;
}

export function EndpointSecurity({
  policies,
  masterAuthEnabled,
  onPolicyUpdate,
}: EndpointSecurityProps) {
  return (
    <div className="space-y-6">
      {/* Master Auth Status Banner */}
      {!masterAuthEnabled && (
        <Alert variant="warning">
          <AlertTriangle className="h-4 w-4" />
          <AlertTitle>Authentication Disabled</AlertTitle>
          <AlertDescription>
            The master authentication switch is OFF. All endpoints are public.
            Enable the <code>auth_enabled</code> feature flag to apply these policies.
          </AlertDescription>
        </Alert>
      )}

      {/* Instructions */}
      <div className="text-sm text-muted-foreground">
        Configure authentication requirements for each module. When authentication
        is enabled, these policies determine whether API keys are required.
      </div>

      {/* Policy Table */}
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="w-[200px]">Module</TableHead>
            <TableHead>Description</TableHead>
            <TableHead className="w-[200px]">Authentication</TableHead>
            <TableHead className="w-[150px]">Last Updated</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {policies.map((policy) => (
            <EndpointPolicyRow
              key={policy.module}
              policy={policy}
              disabled={!masterAuthEnabled}
              onUpdate={onPolicyUpdate}
            />
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

function EndpointPolicyRow({
  policy,
  disabled,
  onUpdate,
}: {
  policy: EndpointPolicy;
  disabled: boolean;
  onUpdate: (module: string, authMode: AuthMode) => Promise<void>;
}) {
  const metadata = MODULE_METADATA[policy.module];
  const Icon = Icons[metadata?.icon || 'Settings'];

  return (
    <TableRow>
      <TableCell>
        <div className="flex items-center gap-2">
          <Icon className="h-4 w-4 text-muted-foreground" />
          <span className="font-medium">{metadata?.label || policy.module}</span>
        </div>
      </TableCell>
      <TableCell className="text-muted-foreground">
        {policy.description || metadata?.description}
      </TableCell>
      <TableCell>
        <Select
          value={policy.auth_mode}
          onValueChange={(value) => onUpdate(policy.module, value as AuthMode)}
          disabled={disabled}
        >
          <SelectTrigger className="w-[180px]">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="no_auth">
              <div className="flex items-center gap-2">
                <Unlock className="h-4 w-4 text-amber-500" />
                No Authentication
              </div>
            </SelectItem>
            <SelectItem value="key_auth">
              <div className="flex items-center gap-2">
                <Lock className="h-4 w-4 text-green-500" />
                Key Authentication
              </div>
            </SelectItem>
          </SelectContent>
        </Select>
      </TableCell>
      <TableCell className="text-sm text-muted-foreground">
        {formatDistanceToNow(new Date(policy.updated_at), { addSuffix: true })}
      </TableCell>
    </TableRow>
  );
}
```

### Visual Design

```
┌──────────────────────────────────────────────────────────────────────────┐
│ ⚠️ Authentication Disabled                                              │
│ The master authentication switch is OFF. All endpoints are public.      │
│ Enable the auth_enabled feature flag to apply these policies.           │
└──────────────────────────────────────────────────────────────────────────┘

Configure authentication requirements for each module. When authentication
is enabled, these policies determine whether API keys are required.

┌──────────────────────────────────────────────────────────────────────────┐
│ Module           │ Description                  │ Authentication  │ Updated │
├──────────────────┼─────────────────────────────┼─────────────────┼─────────┤
│ 📊 Catalog       │ Browse Iceberg metadata     │ [🔓 No Auth ▾]  │ 2h ago  │
│ ⬆️ Ingestion     │ Load data into tables       │ [🔒 Key Auth ▾] │ 5d ago  │
│ 🔄 Wrangling     │ Transform data              │ [🔒 Key Auth ▾] │ 5d ago  │
│ 💻 Query         │ Execute SQL queries         │ [🔓 No Auth ▾]  │ 1h ago  │
│ 📈 Insights      │ Dashboards and charts       │ [🔓 No Auth ▾]  │ 1h ago  │
│ 📜 Logs          │ View system logs            │ [🔒 Key Auth ▾] │ 5d ago  │
│ ⏰ Scheduler     │ Job scheduling              │ [🔒 Key Auth ▾] │ 5d ago  │
│ 🐍 Functions     │ Python functions            │ [🔒 Key Auth ▾] │ 5d ago  │
│ 📝 Gists         │ Code snippets               │ [🔒 Key Auth ▾] │ 5d ago  │
│ ⚙️ Config        │ System configuration        │ [🔒 Key Auth ▾] │ 5d ago  │
│ 👥 Users         │ User management             │ [🔒 Key Auth ▾] │ 5d ago  │
└──────────────────────────────────────────────────────────────────────────┘
```

---

## Security Considerations

### Protected Modules

Certain modules should require authentication regardless of policy:

```python
# Modules that cannot be set to no_auth
PROTECTED_MODULES = {
    "configurations",    # System settings
    "user_management",   # User/role/group management
}

def validate_policy_update(module: str, auth_mode: AuthMode) -> None:
    """Validate that a policy update is allowed."""
    if module in PROTECTED_MODULES and auth_mode == AuthMode.NO_AUTH:
        raise ValueError(
            f"Module '{module}' cannot be set to 'no_auth' for security reasons"
        )
```

### Audit Requirements

All policy changes must be logged:

```python
async def update_policy(
    module: str,
    auth_mode: AuthMode,
    user: CurrentUser,
    request: Request,
) -> EndpointPolicy:
    """Update a policy with audit logging."""
    old_policy = await get_policy(module)

    # Update policy
    new_policy = await save_policy(module, auth_mode, user.id)

    # Audit log
    await log_policy_change(
        policy_id=new_policy.id,
        module=module,
        old_auth_mode=old_policy.auth_mode if old_policy else None,
        new_auth_mode=auth_mode,
        changed_by=user.id,
        ip_address=request.client.host,
        user_agent=request.headers.get("user-agent"),
    )

    # Invalidate cache
    policy_cache.invalidate(module)

    return new_policy
```

### Anonymous User Limitations

When a module is set to `no_auth`, the anonymous user:
- Gets `reader` access only to that specific module
- Cannot access other modules unless they're also `no_auth`
- Cannot perform write operations (contributor level)
- Actions are logged as `anonymous`

---

## Implementation Phases

### Phase 1: Database & API (Backend)

1. Add database schema migration
2. Create `EndpointSecurityRepository`
3. Implement API routes
4. Add policy cache with TTL
5. Unit tests for repository and routes

### Phase 2: Middleware Integration

1. Add endpoint-to-module mapping
2. Modify `AuthMiddleware` to check policies
3. Create module-scoped anonymous user
4. Integration tests for auth flow

### Phase 3: UI Implementation

1. Create TypeScript types
2. Create `EndpointSecurity` component
3. Add to Security tab in Configurations
4. Add audit log viewer
5. E2E tests for configuration flow

### Phase 4: Documentation & Testing

1. Update API reference docs
2. Update authentication docs
3. Add examples to CLAUDE.md
4. Security review
5. Performance testing for policy cache

---

## Testing Strategy

### Unit Tests

```python
# test_endpoint_security_repository.py
def test_get_policy_returns_default_for_new_module():
    policy = repo.get_policy("new_module")
    assert policy.auth_mode == AuthMode.KEY_AUTH

def test_update_policy_creates_audit_log():
    repo.update_policy("catalog", AuthMode.NO_AUTH, user_id)
    audit = repo.get_audit_log("catalog")
    assert len(audit) == 1
    assert audit[0].new_auth_mode == AuthMode.NO_AUTH

def test_protected_module_rejects_no_auth():
    with pytest.raises(ValueError):
        repo.update_policy("user_management", AuthMode.NO_AUTH, user_id)
```

### Integration Tests

```python
# test_auth_middleware_with_policies.py
async def test_no_auth_module_allows_anonymous():
    # Set catalog to no_auth
    await set_policy("catalog", AuthMode.NO_AUTH)

    # Request without credentials
    response = await client.get("/namespaces")
    assert response.status_code == 200

async def test_key_auth_module_requires_credentials():
    # Set ingestion to key_auth
    await set_policy("ingestion", AuthMode.KEY_AUTH)

    # Request without credentials
    response = await client.post("/ingestion/upload")
    assert response.status_code == 401
```

### E2E Tests

```typescript
// endpoint-security.spec.ts
test('can toggle module authentication mode', async ({ page }) => {
  await page.goto('/configurations');
  await page.click('[data-tab="security"]');

  // Find catalog row and change to no_auth
  const catalogRow = page.locator('[data-module="catalog"]');
  await catalogRow.locator('select').selectOption('no_auth');

  // Verify change persisted
  await page.reload();
  await expect(catalogRow.locator('select')).toHaveValue('no_auth');
});
```

---

## Migration & Rollback

### Forward Migration

```sql
-- 002_add_endpoint_security.sql
BEGIN;

CREATE TABLE api_endpoint_policies (...);
CREATE TABLE api_endpoint_policy_audit (...);

-- Seed with defaults (all key_auth)
INSERT INTO api_endpoint_policies (module, auth_mode, description) VALUES
    ('catalog', 'key_auth', 'Browse and manage Iceberg table metadata'),
    -- ... other modules
;

COMMIT;
```

### Rollback

```sql
-- 002_add_endpoint_security_rollback.sql
BEGIN;

DROP TABLE IF EXISTS api_endpoint_policy_audit;
DROP TABLE IF EXISTS api_endpoint_policies;
DROP FUNCTION IF EXISTS get_module_auth_mode;

COMMIT;
```

---

## API Client Updates

Add to `ui/src/lib/api.ts`:

```typescript
// Endpoint Security API
export async function getEndpointPolicies(): Promise<EndpointPolicySummary> {
  const response = await fetch(`${API_URL}/endpoint-security/policies`);
  return response.json();
}

export async function updateEndpointPolicy(
  module: string,
  update: EndpointPolicyUpdate
): Promise<EndpointPolicy> {
  const response = await fetch(`${API_URL}/endpoint-security/policies/${module}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(update),
  });
  return response.json();
}

export async function getEndpointPolicyAudit(
  module?: string
): Promise<EndpointPolicyAudit[]> {
  const url = module
    ? `${API_URL}/endpoint-security/audit?module=${module}`
    : `${API_URL}/endpoint-security/audit`;
  const response = await fetch(url);
  return response.json();
}
```

---

## Performance Considerations

### Policy Cache

- **TTL**: 30 seconds (configurable)
- **Invalidation**: On policy update via API
- **Memory**: ~100 bytes per module × 11 modules = ~1.1 KB
- **Refresh**: Lazy refresh on cache miss

### Database Queries

- **Get policy**: Single indexed lookup by module
- **Batch fetch**: On middleware startup, fetch all policies
- **Connection pooling**: Use existing app DB connection pool

---

## Future Enhancements

1. **IP Allowlisting**: Allow specific IPs for `no_auth` modules
2. **Rate Limits per Module**: Different rate limits based on auth mode
3. **OAuth Scopes**: Module-specific OAuth scope requirements
4. **Time-based Policies**: Enable/disable auth by schedule
5. **Read vs Write**: Separate auth requirements for read/write operations

---

## Acceptance Criteria

- [ ] Administrators can view all module authentication policies
- [ ] Administrators can change policy from `no_auth` to `key_auth` and vice versa
- [ ] Protected modules (configurations, user_management) cannot be set to `no_auth`
- [ ] All policy changes are logged in audit table
- [ ] When `auth_enabled` is OFF, all policies are bypassed (all public)
- [ ] When `auth_enabled` is ON and module is `no_auth`, requests succeed without credentials
- [ ] When `auth_enabled` is ON and module is `key_auth`, requests require valid API key/JWT
- [ ] UI shows warning when master auth is disabled
- [ ] Policy cache invalidates within 30 seconds of update
- [ ] API documentation updated with new endpoints
