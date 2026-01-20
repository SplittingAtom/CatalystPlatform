# Authentication and Role-Based Access Control (RBAC)

## Overview

Implement user authentication and flexible role-based authorization for the Catalyst Data Platform using self-hosted Supabase. The system supports users, groups, service accounts, and configurable personas with granular module-level permissions.

## Goals

1. **Secure Authentication**: JWT-based authentication via self-hosted Supabase
2. **Flexible Authorization**: Admin-configurable personas with per-module access levels
3. **Entity Management**: Users, groups, service accounts with inheritance
4. **Audit Trail**: Complete logging of authentication and authorization events
5. **API Security**: Protect all endpoints with appropriate permissions
6. **Feature Flag Control**: Ability to enable/disable authentication site-wide

## Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              Frontend (Next.js)                              │
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────────────────┐  │
│  │  Login Page     │  │  AuthProvider   │  │  PermissionGate Components  │  │
│  │  (Supabase UI)  │  │  (Context)      │  │  (Conditional Rendering)    │  │
│  └────────┬────────┘  └────────┬────────┘  └──────────────┬──────────────┘  │
│           │                    │                          │                  │
│           └────────────────────┴──────────────────────────┘                  │
│                                │                                             │
└────────────────────────────────┼─────────────────────────────────────────────┘
                                 │ JWT Token (HTTP-only cookie)
                                 ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                              Backend (FastAPI)                               │
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────────────────┐  │
│  │  Auth Middleware │  │  Permission     │  │  Protected Route Handlers   │  │
│  │  (JWT Validation)│  │  Guards         │  │  (Existing + New)           │  │
│  └────────┬────────┘  └────────┬────────┘  └──────────────┬──────────────┘  │
│           │                    │                          │                  │
│           └────────────────────┴──────────────────────────┘                  │
│                                │                                             │
└────────────────────────────────┼─────────────────────────────────────────────┘
                                 │
         ┌───────────────────────┼───────────────────────┐
         ▼                       ▼                       ▼
┌─────────────────┐     ┌─────────────────┐     ┌─────────────────┐
│    Supabase     │     │   PostgreSQL    │     │   Redis         │
│  (Auth Server)  │     │  (App Tables)   │     │  (Sessions)     │
│  - JWT issuer   │     │  - users        │     │  - Token cache  │
│  - OAuth        │     │  - roles        │     │  - Rate limits  │
│  - MFA          │     │  - permissions  │     │                 │
└─────────────────┘     └─────────────────┘     └─────────────────┘
```

### Authentication Flow

```
┌──────────┐     ┌──────────┐     ┌──────────┐     ┌──────────┐
│  User    │     │  Next.js │     │  FastAPI │     │ Supabase │
└────┬─────┘     └────┬─────┘     └────┬─────┘     └────┬─────┘
     │                │                │                │
     │  1. Login      │                │                │
     │───────────────>│                │                │
     │                │  2. Auth       │                │
     │                │───────────────────────────────>│
     │                │                │                │
     │                │  3. JWT Token  │                │
     │                │<───────────────────────────────│
     │                │                │                │
     │  4. Set Cookie │                │                │
     │<───────────────│                │                │
     │                │                │                │
     │  5. API Request (with cookie)   │                │
     │────────────────────────────────>│                │
     │                │                │  6. Validate   │
     │                │                │───────────────>│
     │                │                │  7. User Info  │
     │                │                │<───────────────│
     │                │                │                │
     │                │                │  8. Check Permissions
     │                │                │  (local DB)    │
     │                │                │                │
     │  9. Response   │                │                │
     │<────────────────────────────────│                │
     │                │                │                │
```

### Service Account Flow

```
┌──────────┐     ┌──────────┐     ┌──────────┐
│  Client  │     │  FastAPI │     │ PostgreSQL│
└────┬─────┘     └────┬─────┘     └────┬─────┘
     │                │                │
     │  API Request   │                │
     │  X-API-Key: sk_live_xxx        │
     │───────────────>│                │
     │                │  Validate Key  │
     │                │───────────────>│
     │                │  Permissions   │
     │                │<───────────────│
     │                │                │
     │  Response      │                │
     │<───────────────│                │
     │                │                │
```

## Data Model

### Entity Relationship Diagram

```
┌─────────────────┐       ┌─────────────────┐       ┌─────────────────┐
│     users       │       │   user_groups   │       │     groups      │
├─────────────────┤       ├─────────────────┤       ├─────────────────┤
│ id (PK)         │──┐    │ user_id (FK)    │    ┌──│ id (PK)         │
│ supabase_id     │  └───>│ group_id (FK)   │<───┘  │ name            │
│ email           │       │ created_at      │       │ description     │
│ display_name    │       └─────────────────┘       │ created_at      │
│ role_id (FK)    │──┐                              │ updated_at      │
│ is_super_admin  │  │                              └────────┬────────┘
│ is_active       │  │                                       │
│ created_at      │  │    ┌─────────────────┐               │
│ last_login_at   │  │    │      roles      │               │
└─────────────────┘  │    ├─────────────────┤               │
                     └───>│ id (PK)         │               │
                          │ name            │               │
                          │ description     │               │
                          │ is_system       │               │
                          │ created_at      │               │
                          └────────┬────────┘               │
                                   │                        │
                                   ▼                        ▼
                          ┌─────────────────┐      ┌─────────────────┐
                          │ role_permissions│      │group_permissions│
                          ├─────────────────┤      ├─────────────────┤
                          │ id (PK)         │      │ id (PK)         │
                          │ role_id (FK)    │      │ group_id (FK)   │
                          │ module          │      │ module          │
                          │ access_level    │      │ access_level    │
                          └─────────────────┘      └─────────────────┘

┌─────────────────┐       ┌─────────────────────────┐
│service_accounts │       │ service_account_permissions│
├─────────────────┤       ├─────────────────────────┤
│ id (PK)         │──────>│ service_account_id (FK) │
│ name            │       │ module                  │
│ description     │       │ access_level            │
│ api_key_hash    │       └─────────────────────────┘
│ api_key_prefix  │
│ created_by (FK) │       ┌─────────────────┐
│ expires_at      │       │  auth_audit_log │
│ is_active       │       ├─────────────────┤
│ last_used_at    │       │ id (PK)         │
│ created_at      │       │ timestamp       │
└─────────────────┘       │ event_type      │
                          │ user_id         │
                          │ ip_address      │
                          │ user_agent      │
                          │ details (JSONB) │
                          └─────────────────┘
```

### Design Decisions

#### Groups Have Explicit Permissions (Not Role Inheritance)

Groups have their own `group_permissions` table instead of inheriting from a role. This provides:

1. **Flexibility**: Groups can have custom permission combinations not matching any role
2. **Clarity**: No confusion about whether group or role permissions apply
3. **Granularity**: Admins can grant specific permissions to teams without creating new roles
4. **Separation of Concerns**: Roles define personas; groups define team capabilities

#### Admin as Granular Permissions

Instead of a single `is_admin` boolean, the system uses:

1. **`is_super_admin`**: Full system override (emergency access, system recovery)
2. **`user_management` module permission**: Manage users, groups, roles
3. **`configurations` module permission**: Manage system settings

This enables:
- **Partial admins**: User managers who cannot change configurations
- **Config admins**: System admins who cannot manage users
- **Full admins**: Users with contributor access to both admin modules
- **Super admins**: Override all permission checks (use sparingly)

Groups can grant admin capabilities:
```
"Platform Admins" group -> user_management: contributor, configurations: contributor
"User Support" group -> user_management: contributor, configurations: none
"DevOps" group -> user_management: none, configurations: contributor
```

### Database Schema

```sql
-- Enum types
CREATE TYPE module_type AS ENUM (
    'catalog',
    'ingestion',
    'wrangling',
    'query',
    'logs',
    'scheduler',
    'configurations',
    'user_management'
);

CREATE TYPE access_level AS ENUM (
    'none',
    'reader',
    'contributor'
);

CREATE TYPE audit_event_type AS ENUM (
    'login_success',
    'login_failure',
    'logout',
    'token_refresh',
    'password_change',
    'permission_denied',
    'api_key_created',
    'api_key_revoked',
    'user_created',
    'user_updated',
    'user_deleted',
    'role_created',
    'role_updated',
    'role_deleted',
    'group_created',
    'group_updated',
    'group_deleted',
    'group_permission_changed'
);

-- Roles table (personas)
CREATE TABLE roles (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL UNIQUE,
    description TEXT,
    is_system BOOLEAN DEFAULT FALSE,  -- System roles cannot be deleted
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

-- Role permissions (module access matrix)
CREATE TABLE role_permissions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    role_id UUID NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    module module_type NOT NULL,
    access_level access_level NOT NULL DEFAULT 'none',
    created_at TIMESTAMP DEFAULT NOW(),
    UNIQUE(role_id, module)
);

-- Users table (extends Supabase auth.users)
CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    supabase_id UUID UNIQUE NOT NULL,  -- Links to Supabase auth.users
    email VARCHAR(255) NOT NULL UNIQUE,
    display_name VARCHAR(255),
    role_id UUID REFERENCES roles(id) ON DELETE SET NULL,
    is_super_admin BOOLEAN DEFAULT FALSE,  -- Full system override (use sparingly)
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),
    last_login_at TIMESTAMP
);

CREATE INDEX idx_users_supabase_id ON users(supabase_id);
CREATE INDEX idx_users_email ON users(email);
CREATE INDEX idx_users_role ON users(role_id);

-- Groups table (no role_id - groups have explicit permissions)
CREATE TABLE groups (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL UNIQUE,
    description TEXT,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

-- Group permissions (explicit permissions, not inherited from roles)
CREATE TABLE group_permissions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    module module_type NOT NULL,
    access_level access_level NOT NULL DEFAULT 'none',
    created_at TIMESTAMP DEFAULT NOW(),
    UNIQUE(group_id, module)
);

CREATE INDEX idx_group_permissions_group ON group_permissions(group_id);

-- User-Group membership
CREATE TABLE user_groups (
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    created_at TIMESTAMP DEFAULT NOW(),
    PRIMARY KEY (user_id, group_id)
);

CREATE INDEX idx_user_groups_user ON user_groups(user_id);
CREATE INDEX idx_user_groups_group ON user_groups(group_id);

-- Service accounts
CREATE TABLE service_accounts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL UNIQUE,
    description TEXT,
    api_key_hash VARCHAR(255) NOT NULL,  -- bcrypt/argon2 hash
    api_key_prefix VARCHAR(12) NOT NULL,  -- First 12 chars for identification
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    expires_at TIMESTAMP,  -- NULL = never expires
    is_active BOOLEAN DEFAULT TRUE,
    last_used_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE INDEX idx_service_accounts_prefix ON service_accounts(api_key_prefix);

-- Service account permissions
CREATE TABLE service_account_permissions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    service_account_id UUID NOT NULL REFERENCES service_accounts(id) ON DELETE CASCADE,
    module module_type NOT NULL,
    access_level access_level NOT NULL DEFAULT 'none',
    UNIQUE(service_account_id, module)
);

-- Audit log
CREATE TABLE auth_audit_log (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    timestamp TIMESTAMP DEFAULT NOW(),
    event_type audit_event_type NOT NULL,
    user_id UUID,  -- NULL for failed logins with unknown user
    service_account_id UUID,
    ip_address INET,
    user_agent TEXT,
    details JSONB,
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE INDEX idx_audit_log_timestamp ON auth_audit_log(timestamp DESC);
CREATE INDEX idx_audit_log_user ON auth_audit_log(user_id);
CREATE INDEX idx_audit_log_event ON auth_audit_log(event_type);

-- Insert default roles
INSERT INTO roles (name, description, is_system) VALUES
    ('Data Engineer', 'Full access to data pipeline and transformation tools', TRUE),
    ('Business Analyst', 'Read access to data with query capabilities', TRUE),
    ('Data Scientist', 'Access to query and wrangling for analysis', TRUE);

-- Insert default permissions for Data Engineer
INSERT INTO role_permissions (role_id, module, access_level)
SELECT r.id, m.module, m.access_level
FROM roles r
CROSS JOIN (VALUES
    ('catalog'::module_type, 'contributor'::access_level),
    ('ingestion'::module_type, 'contributor'::access_level),
    ('wrangling'::module_type, 'contributor'::access_level),
    ('query'::module_type, 'contributor'::access_level),
    ('logs'::module_type, 'reader'::access_level),
    ('scheduler'::module_type, 'contributor'::access_level),
    ('configurations'::module_type, 'none'::access_level),
    ('user_management'::module_type, 'none'::access_level)
) AS m(module, access_level)
WHERE r.name = 'Data Engineer';

-- Insert default permissions for Business Analyst
INSERT INTO role_permissions (role_id, module, access_level)
SELECT r.id, m.module, m.access_level
FROM roles r
CROSS JOIN (VALUES
    ('catalog'::module_type, 'reader'::access_level),
    ('ingestion'::module_type, 'none'::access_level),
    ('wrangling'::module_type, 'none'::access_level),
    ('query'::module_type, 'contributor'::access_level),
    ('logs'::module_type, 'none'::access_level),
    ('scheduler'::module_type, 'none'::access_level),
    ('configurations'::module_type, 'none'::access_level),
    ('user_management'::module_type, 'none'::access_level)
) AS m(module, access_level)
WHERE r.name = 'Business Analyst';

-- Insert default permissions for Data Scientist
INSERT INTO role_permissions (role_id, module, access_level)
SELECT r.id, m.module, m.access_level
FROM roles r
CROSS JOIN (VALUES
    ('catalog'::module_type, 'reader'::access_level),
    ('ingestion'::module_type, 'reader'::access_level),
    ('wrangling'::module_type, 'contributor'::access_level),
    ('query'::module_type, 'contributor'::access_level),
    ('logs'::module_type, 'none'::access_level),
    ('scheduler'::module_type, 'reader'::access_level),
    ('configurations'::module_type, 'none'::access_level),
    ('user_management'::module_type, 'none'::access_level)
) AS m(module, access_level)
WHERE r.name = 'Data Scientist';

-- Insert default groups with explicit permissions
INSERT INTO groups (name, description) VALUES
    ('Platform Admins', 'Full administrative access to user management and configurations'),
    ('User Support', 'Can manage users but not system configurations'),
    ('DevOps', 'Can manage system configurations but not users');

-- Platform Admins group permissions (full admin)
INSERT INTO group_permissions (group_id, module, access_level)
SELECT g.id, m.module, m.access_level
FROM groups g
CROSS JOIN (VALUES
    ('catalog'::module_type, 'contributor'::access_level),
    ('ingestion'::module_type, 'contributor'::access_level),
    ('wrangling'::module_type, 'contributor'::access_level),
    ('query'::module_type, 'contributor'::access_level),
    ('logs'::module_type, 'contributor'::access_level),
    ('scheduler'::module_type, 'contributor'::access_level),
    ('configurations'::module_type, 'contributor'::access_level),
    ('user_management'::module_type, 'contributor'::access_level)
) AS m(module, access_level)
WHERE g.name = 'Platform Admins';

-- User Support group permissions (user management only)
INSERT INTO group_permissions (group_id, module, access_level)
SELECT g.id, m.module, m.access_level
FROM groups g
CROSS JOIN (VALUES
    ('catalog'::module_type, 'reader'::access_level),
    ('ingestion'::module_type, 'none'::access_level),
    ('wrangling'::module_type, 'none'::access_level),
    ('query'::module_type, 'reader'::access_level),
    ('logs'::module_type, 'reader'::access_level),
    ('scheduler'::module_type, 'none'::access_level),
    ('configurations'::module_type, 'none'::access_level),
    ('user_management'::module_type, 'contributor'::access_level)
) AS m(module, access_level)
WHERE g.name = 'User Support';

-- DevOps group permissions (configurations only)
INSERT INTO group_permissions (group_id, module, access_level)
SELECT g.id, m.module, m.access_level
FROM groups g
CROSS JOIN (VALUES
    ('catalog'::module_type, 'reader'::access_level),
    ('ingestion'::module_type, 'reader'::access_level),
    ('wrangling'::module_type, 'none'::access_level),
    ('query'::module_type, 'reader'::access_level),
    ('logs'::module_type, 'contributor'::access_level),
    ('scheduler'::module_type, 'reader'::access_level),
    ('configurations'::module_type, 'contributor'::access_level),
    ('user_management'::module_type, 'none'::access_level)
) AS m(module, access_level)
WHERE g.name = 'DevOps';
```

### TypeScript Interfaces

```typescript
// Module types
type Module =
  | 'catalog'
  | 'ingestion'
  | 'wrangling'
  | 'query'
  | 'logs'
  | 'scheduler'
  | 'configurations'
  | 'user_management';

type AccessLevel = 'none' | 'reader' | 'contributor';

// Permission entry (shared by roles, groups, and service accounts)
interface ModulePermission {
  module: Module;
  access_level: AccessLevel;
}

// User
interface User {
  id: string;
  supabase_id: string;
  email: string;
  display_name: string | null;
  role_id: string | null;
  role?: Role;
  is_super_admin: boolean;  // Full system override
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
  groups?: Group[];

  // Computed effective permissions (resolved from role + groups)
  effective_permissions?: ModulePermission[];
}

// Role (Persona - defines common permission sets)
interface Role {
  id: string;
  name: string;
  description: string | null;
  is_system: boolean;
  permissions: ModulePermission[];
}

// Group (with explicit permissions, not role inheritance)
interface Group {
  id: string;
  name: string;
  description: string | null;
  permissions: ModulePermission[];  // Explicit permissions
  member_count?: number;
  created_at: string;
  updated_at: string;
}

// Group with members (for detail views)
interface GroupWithMembers extends Group {
  members: Pick<User, 'id' | 'email' | 'display_name'>[];
}

// Service Account
interface ServiceAccount {
  id: string;
  name: string;
  description: string | null;
  api_key_prefix: string;
  created_by: string | null;
  expires_at: string | null;
  is_active: boolean;
  last_used_at: string | null;
  created_at: string;
  permissions: ModulePermission[];
}

// Computed permission source (for debugging/UI)
interface PermissionSource {
  module: Module;
  access_level: AccessLevel;
  source_type: 'role' | 'group' | 'super_admin';
  source_name: string;  // Role name or group name
}

// User with detailed permission breakdown
interface UserWithPermissionSources extends User {
  permission_sources: PermissionSource[];
}

// Auth context
interface AuthContext {
  user: User | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  permissions: Map<Module, AccessLevel>;

  // Methods
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  hasAccess: (module: Module, level: AccessLevel) => boolean;
  canRead: (module: Module) => boolean;
  canWrite: (module: Module) => boolean;

  // Admin checks (for UI conditional rendering)
  isSuperAdmin: () => boolean;
  canManageUsers: () => boolean;      // user_management: contributor
  canManageConfig: () => boolean;     // configurations: contributor
  isFullAdmin: () => boolean;         // Both user_management and configurations: contributor
}

// API request/response types for group management
interface CreateGroupRequest {
  name: string;
  description?: string;
  permissions: ModulePermission[];
}

interface UpdateGroupRequest {
  name?: string;
  description?: string;
}

interface UpdateGroupPermissionsRequest {
  permissions: ModulePermission[];
}
```

## Permission System

### Default Persona Permissions Matrix (Roles)

| Module | Data Engineer | Business Analyst | Data Scientist |
|--------|---------------|------------------|----------------|
| Catalog | Contributor | Reader | Reader |
| Ingestion | Contributor | None | Reader |
| Wrangling | Contributor | None | Contributor |
| Query | Contributor | Contributor | Contributor |
| Logs | Reader | None | None |
| Scheduler | Contributor | None | Reader |
| Configurations | None | None | None |
| User Management | None | None | None |

### Default Group Permissions Matrix

| Module | Platform Admins | User Support | DevOps |
|--------|-----------------|--------------|--------|
| Catalog | Contributor | Reader | Reader |
| Ingestion | Contributor | None | Reader |
| Wrangling | Contributor | None | None |
| Query | Contributor | Reader | Reader |
| Logs | Contributor | Reader | Contributor |
| Scheduler | Contributor | None | Reader |
| Configurations | Contributor | None | Contributor |
| User Management | Contributor | Contributor | None |

**Note**: Groups have explicit permissions, not inherited from roles. This allows fine-grained admin access.

### Access Level Definitions

| Level | Description | Capabilities |
|-------|-------------|--------------|
| **None** | No access | Cannot see or interact with module |
| **Reader** | Read-only | View data, run queries, browse catalog |
| **Contributor** | Full access | Create, modify, delete resources |

### Admin Access Types

| Type | Description | How to Grant |
|------|-------------|--------------|
| **Super Admin** | Full system override, bypasses all permission checks | Set `is_super_admin = true` on user |
| **Full Admin** | Contributor to both `user_management` and `configurations` | Add to "Platform Admins" group or equivalent |
| **User Admin** | Can manage users, groups, roles | Grant `user_management: contributor` via group |
| **Config Admin** | Can manage system settings | Grant `configurations: contributor` via group |

### Permission Resolution Algorithm

Permission sources are evaluated and the **highest permission wins**:

1. **Super Admin Override**: If `user.is_super_admin = true`, grant Contributor to all modules
2. **User Role Permissions**: Check `user.role_id` -> `role_permissions`
3. **Group Permissions**: Check all groups user belongs to -> `group_permissions` (explicit, not role-based)
4. **Combine All Sources**: Take the highest permission level from all sources
5. **Default**: If no permission found, deny access (None)

```
Permission Resolution Flow:

    User Request for Module X
              │
              ▼
    ┌─────────────────────┐
    │  is_super_admin?    │───Yes──> Return CONTRIBUTOR
    └─────────┬───────────┘
              │ No
              ▼
    ┌─────────────────────┐
    │  Collect all        │
    │  permission sources │
    └─────────┬───────────┘
              │
              ▼
    ┌─────────────────────────────────────┐
    │  Source 1: User's Role Permission   │
    │  (role_permissions for module X)    │
    └─────────┬───────────────────────────┘
              │
              ▼
    ┌─────────────────────────────────────┐
    │  Source 2+: Each Group's Permission │
    │  (group_permissions for module X)   │
    │  [Loop through all user's groups]   │
    └─────────┬───────────────────────────┘
              │
              ▼
    ┌─────────────────────┐
    │  Return MAX level   │
    │  contributor > reader > none
    └─────────────────────┘
```

```python
from enum import IntEnum
from typing import Optional

class AccessLevel(IntEnum):
    NONE = 0
    READER = 1
    CONTRIBUTOR = 2


def get_effective_permission(user: User, module: Module) -> AccessLevel:
    """
    Resolve effective permission for a user on a module.
    Combines user role permissions + group permissions.
    Highest permission wins.
    """
    # Super admin override
    if user.is_super_admin:
        return AccessLevel.CONTRIBUTOR

    max_level = AccessLevel.NONE

    # Source 1: User's direct role
    if user.role:
        role_perm = get_role_permission(user.role, module)
        max_level = max(max_level, role_perm)

    # Source 2+: Group explicit permissions (NOT role inheritance)
    for group in user.groups:
        group_perm = get_group_permission(group, module)
        max_level = max(max_level, group_perm)

    return max_level


def get_role_permission(role: Role, module: Module) -> AccessLevel:
    """Get permission level for a module from a role."""
    for perm in role.permissions:
        if perm.module == module:
            return perm.access_level
    return AccessLevel.NONE


def get_group_permission(group: Group, module: Module) -> AccessLevel:
    """Get permission level for a module from a group's explicit permissions."""
    for perm in group.permissions:
        if perm.module == module:
            return perm.access_level
    return AccessLevel.NONE


def get_all_effective_permissions(user: User) -> dict[Module, AccessLevel]:
    """Get effective permissions for all modules."""
    from models.permissions import ALL_MODULES

    return {
        module: get_effective_permission(user, module)
        for module in ALL_MODULES
    }


def get_permission_sources(user: User, module: Module) -> list[PermissionSource]:
    """
    Get detailed breakdown of where permissions come from.
    Useful for UI debugging and audit.
    """
    sources = []

    if user.is_super_admin:
        sources.append(PermissionSource(
            module=module,
            access_level=AccessLevel.CONTRIBUTOR,
            source_type='super_admin',
            source_name='Super Admin Override'
        ))
        return sources

    # User's direct role
    if user.role:
        role_perm = get_role_permission(user.role, module)
        if role_perm != AccessLevel.NONE:
            sources.append(PermissionSource(
                module=module,
                access_level=role_perm,
                source_type='role',
                source_name=user.role.name
            ))

    # Group permissions
    for group in user.groups:
        group_perm = get_group_permission(group, module)
        if group_perm != AccessLevel.NONE:
            sources.append(PermissionSource(
                module=module,
                access_level=group_perm,
                source_type='group',
                source_name=group.name
            ))

    return sources


# Helper functions for common admin checks
def is_full_admin(user: User) -> bool:
    """Check if user has full admin access (both user_management and configurations)."""
    if user.is_super_admin:
        return True
    return (
        get_effective_permission(user, Module.USER_MANAGEMENT) == AccessLevel.CONTRIBUTOR
        and get_effective_permission(user, Module.CONFIGURATIONS) == AccessLevel.CONTRIBUTOR
    )


def can_manage_users(user: User) -> bool:
    """Check if user can manage users."""
    if user.is_super_admin:
        return True
    return get_effective_permission(user, Module.USER_MANAGEMENT) == AccessLevel.CONTRIBUTOR


def can_manage_config(user: User) -> bool:
    """Check if user can manage configurations."""
    if user.is_super_admin:
        return True
    return get_effective_permission(user, Module.CONFIGURATIONS) == AccessLevel.CONTRIBUTOR
```

## API Endpoints

### Authentication

| Method | Endpoint | Description | Auth Required |
|--------|----------|-------------|---------------|
| POST | `/auth/login` | Login with email/password | No |
| POST | `/auth/logout` | Logout and invalidate session | Yes |
| POST | `/auth/refresh` | Refresh access token | Yes (refresh token) |
| GET | `/auth/me` | Get current user with permissions | Yes |
| POST | `/auth/password/change` | Change password | Yes |
| POST | `/auth/password/reset` | Request password reset | No |

### User Management (Requires `user_management: contributor`)

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/users` | List all users |
| GET | `/users/{id}` | Get user details with effective permissions |
| GET | `/users/{id}/permissions` | Get detailed permission breakdown with sources |
| POST | `/users` | Create user (invites via Supabase) |
| PUT | `/users/{id}` | Update user (role, active status) |
| DELETE | `/users/{id}` | Deactivate user |
| PUT | `/users/{id}/role` | Assign role to user |
| PUT | `/users/{id}/super-admin` | Set/unset super admin flag (requires super admin) |
| GET | `/users/{id}/groups` | Get user's groups |
| PUT | `/users/{id}/groups` | Update user's group memberships |

### Group Management (Requires `user_management: contributor`)

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/groups` | List all groups |
| GET | `/groups/{id}` | Get group details with members and permissions |
| POST | `/groups` | Create group with explicit permissions |
| PUT | `/groups/{id}` | Update group name/description |
| DELETE | `/groups/{id}` | Delete group |
| PUT | `/groups/{id}/permissions` | Update group's explicit permissions |
| GET | `/groups/{id}/members` | List group members |
| POST | `/groups/{id}/members` | Add members to group |
| DELETE | `/groups/{id}/members/{user_id}` | Remove member |

### Role Management (Requires `user_management: contributor`)

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/roles` | List all roles |
| GET | `/roles/{id}` | Get role with permissions |
| POST | `/roles` | Create custom role |
| PUT | `/roles/{id}` | Update role |
| DELETE | `/roles/{id}` | Delete role (if not system) |
| PUT | `/roles/{id}/permissions` | Update permission matrix |

### Service Accounts (Requires `user_management: contributor`)

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/service-accounts` | List service accounts |
| GET | `/service-accounts/{id}` | Get service account details |
| POST | `/service-accounts` | Create service account (returns API key once) |
| PUT | `/service-accounts/{id}` | Update service account |
| DELETE | `/service-accounts/{id}` | Revoke service account |
| POST | `/service-accounts/{id}/rotate` | Rotate API key |
| PUT | `/service-accounts/{id}/permissions` | Update permissions |

### Audit Log (Requires `user_management: reader` or `configurations: reader`)

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/audit-log` | Query audit events |
| GET | `/audit-log/export` | Export audit log as CSV |

### Request/Response Examples

**Login**
```json
POST /auth/login
{
  "email": "user@example.com",
  "password": "secure_password"
}

Response (200):
{
  "user": {
    "id": "uuid",
    "email": "user@example.com",
    "display_name": "John Doe",
    "is_super_admin": false,
    "role": {
      "name": "Data Engineer",
      "permissions": [
        {"module": "catalog", "access_level": "contributor"},
        {"module": "ingestion", "access_level": "contributor"},
        ...
      ]
    },
    "groups": [
      {
        "id": "uuid",
        "name": "DevOps",
        "permissions": [
          {"module": "configurations", "access_level": "contributor"},
          {"module": "logs", "access_level": "contributor"},
          ...
        ]
      }
    ],
    "effective_permissions": [
      {"module": "catalog", "access_level": "contributor"},
      {"module": "ingestion", "access_level": "contributor"},
      {"module": "configurations", "access_level": "contributor"},
      ...
    ]
  },
  "session": {
    "access_token": "eyJ...",
    "refresh_token": "eyJ...",
    "expires_at": "2024-01-20T12:00:00Z"
  }
}
```

**Create Group with Explicit Permissions**
```json
POST /groups
{
  "name": "Data Platform Team",
  "description": "Full data platform access with partial admin",
  "permissions": [
    {"module": "catalog", "access_level": "contributor"},
    {"module": "ingestion", "access_level": "contributor"},
    {"module": "wrangling", "access_level": "contributor"},
    {"module": "query", "access_level": "contributor"},
    {"module": "logs", "access_level": "contributor"},
    {"module": "scheduler", "access_level": "contributor"},
    {"module": "configurations", "access_level": "reader"},
    {"module": "user_management", "access_level": "none"}
  ]
}

Response (201):
{
  "id": "uuid",
  "name": "Data Platform Team",
  "description": "Full data platform access with partial admin",
  "permissions": [...],
  "member_count": 0,
  "created_at": "2024-01-15T10:00:00Z",
  "updated_at": "2024-01-15T10:00:00Z"
}
```

**Update Group Permissions**
```json
PUT /groups/{id}/permissions
{
  "permissions": [
    {"module": "catalog", "access_level": "contributor"},
    {"module": "ingestion", "access_level": "contributor"},
    {"module": "wrangling", "access_level": "contributor"},
    {"module": "query", "access_level": "contributor"},
    {"module": "logs", "access_level": "contributor"},
    {"module": "scheduler", "access_level": "contributor"},
    {"module": "configurations", "access_level": "contributor"},
    {"module": "user_management", "access_level": "reader"}
  ]
}
```

**Get User Permission Sources (Debugging)**
```json
GET /users/{id}/permissions

Response (200):
{
  "user_id": "uuid",
  "effective_permissions": [
    {"module": "catalog", "access_level": "contributor"},
    {"module": "configurations", "access_level": "contributor"},
    ...
  ],
  "permission_sources": [
    {
      "module": "catalog",
      "access_level": "contributor",
      "source_type": "role",
      "source_name": "Data Engineer"
    },
    {
      "module": "catalog",
      "access_level": "reader",
      "source_type": "group",
      "source_name": "DevOps"
    },
    {
      "module": "configurations",
      "access_level": "contributor",
      "source_type": "group",
      "source_name": "DevOps"
    }
  ]
}
```

**Create Role**
```json
POST /roles
{
  "name": "Analytics Lead",
  "description": "Senior analyst with wrangling access",
  "permissions": [
    {"module": "catalog", "access_level": "reader"},
    {"module": "ingestion", "access_level": "none"},
    {"module": "wrangling", "access_level": "contributor"},
    {"module": "query", "access_level": "contributor"},
    {"module": "logs", "access_level": "reader"},
    {"module": "scheduler", "access_level": "reader"},
    {"module": "configurations", "access_level": "none"},
    {"module": "user_management", "access_level": "none"}
  ]
}
```

**Create Service Account**
```json
POST /service-accounts
{
  "name": "etl-pipeline-prod",
  "description": "Production ETL pipeline automation",
  "expires_at": "2025-01-01T00:00:00Z",
  "permissions": [
    {"module": "catalog", "access_level": "reader"},
    {"module": "ingestion", "access_level": "contributor"},
    {"module": "query", "access_level": "contributor"}
  ]
}

Response (201):
{
  "id": "uuid",
  "name": "etl-pipeline-prod",
  "api_key": "sk_live_a1b2c3d4e5f6g7h8i9j0...",  // Only shown once!
  "api_key_prefix": "sk_live_a1b2",
  "permissions": [...]
}
```

## Frontend Integration

### Supabase Client Setup

```typescript
// lib/supabase/client.ts
import { createBrowserClient } from '@supabase/ssr'

export function createClient() {
  return createBrowserClient(
    process.env.NEXT_PUBLIC_SUPABASE_URL!,
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY!
  )
}

// lib/supabase/server.ts
import { createServerClient } from '@supabase/ssr'
import { cookies } from 'next/headers'

export function createClient() {
  const cookieStore = cookies()

  return createServerClient(
    process.env.NEXT_PUBLIC_SUPABASE_URL!,
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY!,
    {
      cookies: {
        get(name: string) {
          return cookieStore.get(name)?.value
        },
        set(name: string, value: string, options) {
          cookieStore.set({ name, value, ...options })
        },
        remove(name: string, options) {
          cookieStore.set({ name, value: '', ...options })
        },
      },
    }
  )
}
```

### Auth Provider

```typescript
// components/auth/auth-provider.tsx
"use client";

import { createContext, useContext, useEffect, useState, useCallback } from "react";
import { createClient } from "@/lib/supabase/client";
import type { User, Module, AccessLevel, ModulePermission } from "@/types/auth";

const ALL_MODULES: Module[] = [
  'catalog', 'ingestion', 'wrangling', 'query',
  'logs', 'scheduler', 'configurations', 'user_management'
];

const LEVEL_ORDER: Record<AccessLevel, number> = {
  none: 0,
  reader: 1,
  contributor: 2
};

interface AuthContextType {
  user: User | null;
  isLoading: boolean;
  permissions: Map<Module, AccessLevel>;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  hasAccess: (module: Module, level: AccessLevel) => boolean;
  canRead: (module: Module) => boolean;
  canWrite: (module: Module) => boolean;
  // Admin checks
  isSuperAdmin: () => boolean;
  canManageUsers: () => boolean;
  canManageConfig: () => boolean;
  isFullAdmin: () => boolean;
}

const AuthContext = createContext<AuthContextType | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [permissions, setPermissions] = useState<Map<Module, AccessLevel>>(new Map());

  const supabase = createClient();

  useEffect(() => {
    // Check initial session
    checkSession();

    // Listen for auth changes
    const { data: { subscription } } = supabase.auth.onAuthStateChange(
      async (event, session) => {
        if (session) {
          await fetchUserProfile(session.user.id);
        } else {
          setUser(null);
          setPermissions(new Map());
        }
        setIsLoading(false);
      }
    );

    return () => subscription.unsubscribe();
  }, []);

  async function checkSession() {
    const { data: { session } } = await supabase.auth.getSession();
    if (session) {
      await fetchUserProfile(session.user.id);
    }
    setIsLoading(false);
  }

  async function fetchUserProfile(supabaseId: string) {
    const response = await fetch("/api/auth/me");
    if (response.ok) {
      const data = await response.json();
      setUser(data.user);

      // Build permissions map using effective_permissions from server
      // Server already resolves: super_admin override + role + groups
      const perms = new Map<Module, AccessLevel>();

      if (data.user.effective_permissions) {
        // Server-computed effective permissions (preferred)
        data.user.effective_permissions.forEach((p: ModulePermission) => {
          perms.set(p.module, p.access_level);
        });
      } else {
        // Fallback: Client-side resolution (for backward compatibility)
        const resolvedPerms = resolvePermissions(data.user);
        resolvedPerms.forEach((level, module) => {
          perms.set(module, level);
        });
      }

      setPermissions(perms);
    }
  }

  /**
   * Client-side permission resolution (fallback if server doesn't provide effective_permissions)
   * Implements: super_admin override > role permissions + group permissions (highest wins)
   */
  function resolvePermissions(userData: User): Map<Module, AccessLevel> {
    const perms = new Map<Module, AccessLevel>();

    // Super admin override: contributor to everything
    if (userData.is_super_admin) {
      ALL_MODULES.forEach(m => perms.set(m, 'contributor'));
      return perms;
    }

    // Initialize all modules to 'none'
    ALL_MODULES.forEach(m => perms.set(m, 'none'));

    // Source 1: User's direct role permissions
    if (userData.role?.permissions) {
      userData.role.permissions.forEach((p: ModulePermission) => {
        const current = perms.get(p.module) || 'none';
        if (LEVEL_ORDER[p.access_level] > LEVEL_ORDER[current]) {
          perms.set(p.module, p.access_level);
        }
      });
    }

    // Source 2+: Group explicit permissions (highest wins)
    if (userData.groups) {
      userData.groups.forEach(group => {
        if (group.permissions) {
          group.permissions.forEach((p: ModulePermission) => {
            const current = perms.get(p.module) || 'none';
            if (LEVEL_ORDER[p.access_level] > LEVEL_ORDER[current]) {
              perms.set(p.module, p.access_level);
            }
          });
        }
      });
    }

    return perms;
  }

  const hasAccess = useCallback((module: Module, level: AccessLevel): boolean => {
    // Super admin bypass
    if (user?.is_super_admin) return true;

    const userLevel = permissions.get(module) || 'none';
    return LEVEL_ORDER[userLevel] >= LEVEL_ORDER[level];
  }, [user, permissions]);

  const canRead = useCallback((module: Module): boolean => {
    return hasAccess(module, 'reader');
  }, [hasAccess]);

  const canWrite = useCallback((module: Module): boolean => {
    return hasAccess(module, 'contributor');
  }, [hasAccess]);

  // Admin check helpers
  const isSuperAdmin = useCallback((): boolean => {
    return user?.is_super_admin ?? false;
  }, [user]);

  const canManageUsers = useCallback((): boolean => {
    return hasAccess('user_management', 'contributor');
  }, [hasAccess]);

  const canManageConfig = useCallback((): boolean => {
    return hasAccess('configurations', 'contributor');
  }, [hasAccess]);

  const isFullAdmin = useCallback((): boolean => {
    return canManageUsers() && canManageConfig();
  }, [canManageUsers, canManageConfig]);

  async function login(email: string, password: string) {
    const { error } = await supabase.auth.signInWithPassword({ email, password });
    if (error) throw error;
  }

  async function logout() {
    await supabase.auth.signOut();
    setUser(null);
    setPermissions(new Map());
  }

  return (
    <AuthContext.Provider value={{
      user,
      isLoading,
      permissions,
      login,
      logout,
      hasAccess,
      canRead,
      canWrite,
      isSuperAdmin,
      canManageUsers,
      canManageConfig,
      isFullAdmin,
    }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used within AuthProvider");
  }
  return context;
}
```

### Permission Gate Component

```typescript
// components/auth/permission-gate.tsx
"use client";

import { useAuth } from "./auth-provider";
import type { Module, AccessLevel } from "@/types/auth";

interface PermissionGateProps {
  module: Module;
  level?: AccessLevel;
  children: React.ReactNode;
  fallback?: React.ReactNode;
}

export function PermissionGate({
  module,
  level = "reader",
  children,
  fallback = null,
}: PermissionGateProps) {
  const { hasAccess, isLoading } = useAuth();

  if (isLoading) {
    return null; // Or loading spinner
  }

  if (!hasAccess(module, level)) {
    return <>{fallback}</>;
  }

  return <>{children}</>;
}
```

### Protected Route

```typescript
// components/auth/protected-route.tsx
"use client";

import { useAuth } from "./auth-provider";
import { useRouter } from "next/navigation";
import { useEffect } from "react";
import type { Module, AccessLevel } from "@/types/auth";

interface ProtectedRouteProps {
  module?: Module;
  level?: AccessLevel;
  requireSuperAdmin?: boolean;      // Requires is_super_admin = true
  requireUserManagement?: boolean;  // Requires user_management: contributor
  requireConfigManagement?: boolean; // Requires configurations: contributor
  requireFullAdmin?: boolean;       // Requires both user_management and configurations: contributor
  children: React.ReactNode;
}

export function ProtectedRoute({
  module,
  level = "reader",
  requireSuperAdmin = false,
  requireUserManagement = false,
  requireConfigManagement = false,
  requireFullAdmin = false,
  children,
}: ProtectedRouteProps) {
  const {
    user,
    isLoading,
    hasAccess,
    isSuperAdmin,
    canManageUsers,
    canManageConfig,
    isFullAdmin,
  } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (isLoading) return;

    if (!user) {
      router.push("/login");
      return;
    }

    // Super admin requirement (strictest)
    if (requireSuperAdmin && !isSuperAdmin()) {
      router.push("/unauthorized");
      return;
    }

    // Full admin requirement (both user_management and configurations)
    if (requireFullAdmin && !isFullAdmin()) {
      router.push("/unauthorized");
      return;
    }

    // User management requirement
    if (requireUserManagement && !canManageUsers()) {
      router.push("/unauthorized");
      return;
    }

    // Config management requirement
    if (requireConfigManagement && !canManageConfig()) {
      router.push("/unauthorized");
      return;
    }

    // Module-level permission check
    if (module && !hasAccess(module, level)) {
      router.push("/unauthorized");
      return;
    }
  }, [
    user,
    isLoading,
    module,
    level,
    requireSuperAdmin,
    requireUserManagement,
    requireConfigManagement,
    requireFullAdmin,
  ]);

  if (isLoading) {
    return <div>Loading...</div>;
  }

  if (!user) {
    return null;
  }

  return <>{children}</>;
}

// Usage examples:
// <ProtectedRoute module="catalog" level="reader"> - Basic module access
// <ProtectedRoute requireUserManagement> - User admin pages
// <ProtectedRoute requireConfigManagement> - Config admin pages
// <ProtectedRoute requireFullAdmin> - Full admin pages
// <ProtectedRoute requireSuperAdmin> - Super admin only (rare)
```

### Updated Tab Visibility

```typescript
// app/page.tsx (updated)
export default function Home() {
  const { canRead, canWrite, user } = useAuth();

  return (
    <Tabs>
      <header>
        <TabsList>
          {canRead("catalog") && (
            <TabsTrigger value="catalog">Catalog</TabsTrigger>
          )}
          {canRead("ingestion") && (
            <TabsTrigger value="ingestion">Ingestion</TabsTrigger>
          )}
          {canRead("wrangling") && (
            <TabsTrigger value="wrangling">Wrangling</TabsTrigger>
          )}
          {canRead("query") && (
            <TabsTrigger value="query">Query</TabsTrigger>
          )}
        </TabsList>

        <TabsList>
          {canRead("logs") && (
            <TabsTrigger value="logs">Logs</TabsTrigger>
          )}
          {canRead("scheduler") && (
            <TabsTrigger value="scheduler">Scheduler</TabsTrigger>
          )}
        </TabsList>
      </header>
    </Tabs>
  );
}
```

## Backend Integration

### Auth Middleware

```python
# api/middleware/auth.py
from typing import Optional
from fastapi import Request, HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
import httpx

from config import get_settings

security = HTTPBearer(auto_error=False)

SUPABASE_URL = get_settings().supabase.url
SUPABASE_KEY = get_settings().supabase.service_key


async def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
) -> Optional[dict]:
    """Extract and validate user from JWT token."""

    # Check for API key first (service accounts)
    api_key = request.headers.get("X-API-Key")
    if api_key:
        return await validate_api_key(api_key)

    # Check for JWT token
    token = None
    if credentials:
        token = credentials.credentials
    else:
        # Check cookie
        token = request.cookies.get("sb-access-token")

    if not token:
        return None

    # Validate with Supabase
    async with httpx.AsyncClient() as client:
        response = await client.get(
            f"{SUPABASE_URL}/auth/v1/user",
            headers={"Authorization": f"Bearer {token}"}
        )

        if response.status_code != 200:
            return None

        supabase_user = response.json()

    # Get app user with permissions
    from core.auth import get_user_by_supabase_id
    user = await get_user_by_supabase_id(supabase_user["id"])

    return user


async def validate_api_key(api_key: str) -> Optional[dict]:
    """Validate service account API key."""
    if not api_key.startswith("sk_live_"):
        return None

    prefix = api_key[:12]

    from core.auth import get_service_account_by_prefix, verify_api_key

    account = await get_service_account_by_prefix(prefix)
    if not account or not account.is_active:
        return None

    if not verify_api_key(api_key, account.api_key_hash):
        return None

    # Check expiration
    if account.expires_at and account.expires_at < datetime.utcnow():
        return None

    # Update last_used_at
    await update_service_account_last_used(account.id)

    return {
        "type": "service_account",
        "id": account.id,
        "name": account.name,
        "permissions": account.permissions,
    }
```

### Permission Guards

```python
# api/middleware/permissions.py
from enum import Enum, IntEnum
from typing import Callable, Optional
from fastapi import HTTPException, Depends

from api.middleware.auth import get_current_user


class Module(str, Enum):
    CATALOG = "catalog"
    INGESTION = "ingestion"
    WRANGLING = "wrangling"
    QUERY = "query"
    LOGS = "logs"
    SCHEDULER = "scheduler"
    CONFIGURATIONS = "configurations"
    USER_MANAGEMENT = "user_management"


class AccessLevel(IntEnum):
    """Access levels as integers for easy comparison."""
    NONE = 0
    READER = 1
    CONTRIBUTOR = 2

    @classmethod
    def from_string(cls, s: str) -> "AccessLevel":
        return cls[s.upper()]


def get_effective_permission(user: dict, module: Module) -> AccessLevel:
    """
    Resolve effective permission for a user on a module.
    Combines: super_admin override + user role + group permissions.
    Highest permission wins.
    """
    # Super admin override
    if user.get("is_super_admin"):
        return AccessLevel.CONTRIBUTOR

    max_level = AccessLevel.NONE

    # Source 1: User's direct role permissions
    role = user.get("role")
    if role and role.get("permissions"):
        for perm in role["permissions"]:
            if perm["module"] == module.value:
                level = AccessLevel.from_string(perm["access_level"])
                max_level = max(max_level, level)

    # Source 2+: Group explicit permissions (NOT role inheritance)
    groups = user.get("groups", [])
    for group in groups:
        group_perms = group.get("permissions", [])
        for perm in group_perms:
            if perm["module"] == module.value:
                level = AccessLevel.from_string(perm["access_level"])
                max_level = max(max_level, level)

    return max_level


def get_all_effective_permissions(user: dict) -> dict[str, AccessLevel]:
    """Get effective permissions for all modules."""
    return {
        module.value: get_effective_permission(user, module)
        for module in Module
    }


def require_auth(user: dict = Depends(get_current_user)):
    """Require authenticated user."""
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


def require_super_admin(user: dict = Depends(require_auth)):
    """Require super admin user (full system override)."""
    if not user.get("is_super_admin"):
        raise HTTPException(status_code=403, detail="Super admin access required")
    return user


def require_user_management(user: dict = Depends(require_auth)):
    """Require user management contributor access."""
    level = get_effective_permission(user, Module.USER_MANAGEMENT)
    if level < AccessLevel.CONTRIBUTOR:
        raise HTTPException(
            status_code=403,
            detail="User management access required"
        )
    return user


def require_config_management(user: dict = Depends(require_auth)):
    """Require configurations contributor access."""
    level = get_effective_permission(user, Module.CONFIGURATIONS)
    if level < AccessLevel.CONTRIBUTOR:
        raise HTTPException(
            status_code=403,
            detail="Configuration management access required"
        )
    return user


def require_access(module: Module, level: AccessLevel = AccessLevel.READER):
    """Factory for permission check dependency."""

    def check_permission(user: dict = Depends(require_auth)):
        # Super admin bypass
        if user.get("is_super_admin"):
            return user

        # Service account check (service accounts have explicit permissions)
        if user.get("type") == "service_account":
            perms = user.get("permissions", [])
            for p in perms:
                if p["module"] == module.value:
                    perm_level = AccessLevel.from_string(p["access_level"])
                    if perm_level >= level:
                        return user
            raise HTTPException(
                status_code=403,
                detail=f"Service account lacks {level.name.lower()} access to {module.value}"
            )

        # User permission check (role + groups combined)
        user_level = get_effective_permission(user, module)

        if user_level < level:
            raise HTTPException(
                status_code=403,
                detail=f"Requires {level.name.lower()} access to {module.value}"
            )

        return user

    return check_permission


# Convenience decorators for common patterns
def require_catalog_read():
    return require_access(Module.CATALOG, AccessLevel.READER)

def require_catalog_write():
    return require_access(Module.CATALOG, AccessLevel.CONTRIBUTOR)

def require_ingestion_write():
    return require_access(Module.INGESTION, AccessLevel.CONTRIBUTOR)

def require_query_read():
    return require_access(Module.QUERY, AccessLevel.READER)


# Example usage in routes
@router.post("/ingest/{namespace}/{table}/csv")
async def ingest_csv(
    namespace: str,
    table: str,
    file: UploadFile,
    user: dict = Depends(require_access(Module.INGESTION, AccessLevel.CONTRIBUTOR)),
):
    # User has contributor access to ingestion
    ...


@router.get("/tables")
async def list_tables(
    user: dict = Depends(require_access(Module.CATALOG, AccessLevel.READER)),
):
    # User has at least reader access to catalog
    ...


# Admin endpoints now use granular permissions instead of is_admin flag
@router.get("/users")
async def list_users(
    user: dict = Depends(require_user_management),
):
    # User has user_management: contributor (from role or group)
    ...


@router.put("/config/s3")
async def update_s3_config(
    config: S3Config,
    user: dict = Depends(require_config_management),
):
    # User has configurations: contributor (from role or group)
    ...


@router.put("/users/{id}/super-admin")
async def set_super_admin(
    id: str,
    is_super_admin: bool,
    user: dict = Depends(require_super_admin),
):
    # Only super admins can grant/revoke super admin status
    ...
```

## Service Account Details

### API Key Format

```
sk_live_a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6
└─┬──┘ └─────────────┬─────────────────┘
prefix (12)      random (32 chars)
```

- **Prefix**: `sk_live_` + first 4 chars of random = 12 chars total
- **Random**: 32 characters of cryptographically secure random (256 bits)
- **Storage**: Only hash is stored, prefix for identification
- **Display**: Show only `sk_live_a1b2...` after creation

### Key Generation

```python
import secrets
import bcrypt

def generate_api_key() -> tuple[str, str, str]:
    """Generate API key, returning (full_key, prefix, hash)."""
    random_part = secrets.token_hex(16)  # 32 chars
    full_key = f"sk_live_{random_part}"
    prefix = full_key[:12]
    key_hash = bcrypt.hashpw(full_key.encode(), bcrypt.gensalt()).decode()

    return full_key, prefix, key_hash


def verify_api_key(api_key: str, stored_hash: str) -> bool:
    """Verify API key against stored hash."""
    return bcrypt.checkpw(api_key.encode(), stored_hash.encode())
```

## Implementation Phases

### Phase 1: Foundation (Week 1)

**Backend**:
- [ ] Set up self-hosted Supabase (Docker)
- [ ] Create database schema (roles, users, permissions tables)
- [ ] Implement auth middleware (JWT validation)
- [ ] Create `/auth/login`, `/auth/logout`, `/auth/me` endpoints
- [ ] Seed default roles (Data Engineer, Business Analyst, Data Scientist)

**Frontend**:
- [ ] Add Supabase client libraries
- [ ] Create AuthProvider context
- [ ] Create login page

### Phase 2: User Authentication (Week 2)

**Backend**:
- [ ] User profile sync with Supabase
- [ ] Permission resolution logic
- [ ] Protect existing API routes with permission guards

**Frontend**:
- [ ] Protected route wrapper
- [ ] Session persistence
- [ ] Auto-refresh token handling
- [ ] Logout flow

### Phase 3: Authorization UI (Week 3)

**Backend**:
- [ ] User CRUD endpoints (admin only)
- [ ] Role CRUD endpoints (admin only)
- [ ] Group CRUD endpoints (admin only)

**Frontend**:
- [ ] User Management page (list, create, edit users)
- [ ] Role editor with permission matrix
- [ ] Group management
- [ ] Tab visibility based on permissions

### Phase 4: Service Accounts (Week 4)

**Backend**:
- [ ] Service account CRUD
- [ ] API key generation and validation
- [ ] Key rotation endpoint
- [ ] Service account permission checks

**Frontend**:
- [ ] Service account management UI
- [ ] API key display (one-time)
- [ ] Key rotation workflow

### Phase 5: Audit & Security (Week 5)

**Backend**:
- [ ] Audit logging for all auth events
- [ ] Rate limiting on auth endpoints
- [ ] Session invalidation
- [ ] Security headers

**Frontend**:
- [ ] Audit log viewer (admin)
- [ ] Security settings page
- [ ] Session management (view active sessions)

### Phase 6: Polish & Testing (Week 6)

- [ ] End-to-end testing
- [ ] Performance optimization (caching)
- [ ] Documentation
- [ ] Migration guide for existing deployments

## UI Mockups

### Login Page

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                                                                             │
│                           ┌─────────────────────┐                           │
│                           │      ⚛ Catalyst     │                           │
│                           │    Data Platform    │                           │
│                           └─────────────────────┘                           │
│                                                                             │
│                    ┌─────────────────────────────────┐                      │
│                    │                                 │                      │
│                    │  Email                          │                      │
│                    │  ┌─────────────────────────┐    │                      │
│                    │  │ user@example.com        │    │                      │
│                    │  └─────────────────────────┘    │                      │
│                    │                                 │                      │
│                    │  Password                       │                      │
│                    │  ┌─────────────────────────┐    │                      │
│                    │  │ ••••••••••••           │    │                      │
│                    │  └─────────────────────────┘    │                      │
│                    │                                 │                      │
│                    │  ┌─────────────────────────┐    │                      │
│                    │  │        Sign In          │    │                      │
│                    │  └─────────────────────────┘    │                      │
│                    │                                 │                      │
│                    │  Forgot password?               │                      │
│                    │                                 │                      │
│                    └─────────────────────────────────┘                      │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

### User Management Page

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  User Management                                    [+ Invite User]         │
├─────────────────────────────────────────────────────────────────────────────┤
│  [Users]  [Groups]  [Roles]  [Service Accounts]                             │
├─────────────────────────────────────────────────────────────────────────────┤
│  Search: [________________________] [Filter by Role ▼] [Filter Status ▼]    │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  ┌─ Users ────────────────────────────────────────────────────────────────┐ │
│  │ ☐ │ Name             │ Email                │ Role           │ Groups      │ Status │ │
│  │───┼──────────────────┼──────────────────────┼────────────────┼─────────────┼────────│ │
│  │ ☐ │ John Doe ★       │ john@example.com     │ Data Engineer  │ Platform Admins │ ● Active│ │
│  │ ☐ │ Jane Smith       │ jane@example.com     │ Business Analyst│ User Support   │ ● Active│ │
│  │ ☐ │ Bob Wilson       │ bob@example.com      │ Data Scientist │ -              │ ○ Inactive│
│  │ ☐ │ Alice Johnson    │ alice@example.com    │ Data Engineer  │ DevOps         │ ● Active│ │
│  └────────────────────────────────────────────────────────────────────────┘ │
│                                                                             │
│  ★ = Super Admin                                   [< 1 2 3 ... 10 >]       │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Groups Tab

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  User Management                                      [+ Create Group]      │
├─────────────────────────────────────────────────────────────────────────────┤
│  [Users]  [Groups]  [Roles]  [Service Accounts]                             │
├─────────────────────────────────────────────────────────────────────────────┤
│  Search: [________________________]                                         │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  ┌─ Groups ───────────────────────────────────────────────────────────────┐ │
│  │ Name              │ Description                        │ Members │ Admin │ │
│  │───────────────────┼────────────────────────────────────┼─────────┼───────│ │
│  │ Platform Admins   │ Full administrative access         │ 2       │ Full  │ │
│  │ User Support      │ User management only               │ 3       │ Users │ │
│  │ DevOps            │ System configurations only         │ 4       │ Config│ │
│  │ Data Platform Team│ Full data access, partial admin    │ 8       │ -     │ │
│  └────────────────────────────────────────────────────────────────────────┘ │
│                                                                             │
│  Admin column shows: Full (both), Users (user_management), Config, or -     │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Group Editor Dialog

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  Edit Group: DevOps                                                    [✕]  │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  Name:        [DevOps                                          ]           │
│  Description: [System configurations only                      ]           │
│                                                                             │
│  ┌─ Explicit Permissions ───────────────────────────────────────────────┐  │
│  │                                                                      │  │
│  │  Module          │ None │ Reader │ Contributor │                     │  │
│  │  ─────────────────────────────────────────────                      │  │
│  │  Catalog         │  ○   │   ●    │     ○       │                     │  │
│  │  Ingestion       │  ○   │   ●    │     ○       │                     │  │
│  │  Wrangling       │  ●   │   ○    │     ○       │                     │  │
│  │  Query           │  ○   │   ●    │     ○       │                     │  │
│  │  Logs            │  ○   │   ○    │     ●       │                     │  │
│  │  Scheduler       │  ○   │   ●    │     ○       │                     │  │
│  │  Configurations  │  ○   │   ○    │     ●       │  ← Config admin     │  │
│  │  User Management │  ●   │   ○    │     ○       │                     │  │
│  │                                                                      │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│                                                                             │
│  ┌─ Members (4) ────────────────────────────────────────────────────────┐  │
│  │  Alice Johnson, Charlie Brown, Diana Prince, Eve Wilson              │  │
│  │                                               [Manage Members...]    │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│                                                                             │
│  Note: Group permissions are additive with user's role permissions.         │
│  The highest permission level from any source is applied.                   │
│                                                                             │
│                                           [Cancel]  [Save Changes]          │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Role Editor Dialog

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  Edit Role: Data Engineer                                            [✕]   │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  Name:        [Data Engineer                                    ]          │
│  Description: [Full access to data pipeline and transformation  ]          │
│                                                                             │
│  ┌─ Permissions ──────────────────────────────────────────────────────────┐ │
│  │                                                                        │ │
│  │  Module          │ None │ Reader │ Contributor │                       │ │
│  │  ─────────────────────────────────────────────                        │ │
│  │  Catalog         │  ○   │   ○    │     ●       │                       │ │
│  │  Ingestion       │  ○   │   ○    │     ●       │                       │ │
│  │  Wrangling       │  ○   │   ○    │     ●       │                       │ │
│  │  Query           │  ○   │   ○    │     ●       │                       │ │
│  │  Logs            │  ○   │   ●    │     ○       │                       │ │
│  │  Scheduler       │  ○   │   ○    │     ●       │                       │ │
│  │  Configurations  │  ●   │   ○    │     ○       │                       │ │
│  │  User Management │  ●   │   ○    │     ○       │                       │ │
│  │                                                                        │ │
│  └────────────────────────────────────────────────────────────────────────┘ │
│                                                                             │
│  ⚠ This is a system role. Some restrictions apply.                         │
│                                                                             │
│                                           [Cancel]  [Save Changes]          │
└─────────────────────────────────────────────────────────────────────────────┘
```

## Security Considerations

### Token Security
- Access tokens: 15 minute expiration
- Refresh tokens: 7 day expiration, HTTP-only cookie
- Tokens invalidated on password change
- Support for token revocation

### API Key Security
- 256-bit cryptographically random keys
- Only hash stored in database
- Optional expiration dates
- Audit log of all API key usage
- Rate limiting per key

### CORS Configuration
```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://192.168.1.18:3000"],
    allow_credentials=True,  # Required for cookies
    allow_methods=["*"],
    allow_headers=["*"],
)
```

### Rate Limiting
| Endpoint | Limit |
|----------|-------|
| `/auth/login` | 5 requests/minute per IP |
| `/auth/password/reset` | 3 requests/hour per email |
| API endpoints | 1000 requests/minute per user |
| Service accounts | Configurable per account |

### Audit Requirements
Log the following events:
- All login attempts (success and failure)
- Logout events
- Password changes
- Permission denied events
- API key creation/rotation/revocation
- User/role/group changes
- Admin actions

## Environment Variables

```bash
# Supabase Configuration
SUPABASE_URL=http://192.168.1.18:8080
SUPABASE_ANON_KEY=your-anon-key
SUPABASE_SERVICE_KEY=your-service-key
SUPABASE_JWT_SECRET=your-jwt-secret

# Session Configuration
SESSION_COOKIE_NAME=catalyst-session
SESSION_COOKIE_SECURE=true  # false for local dev
SESSION_COOKIE_HTTPONLY=true
SESSION_COOKIE_SAMESITE=lax

# Rate Limiting
RATE_LIMIT_ENABLED=true
RATE_LIMIT_REDIS_URL=redis://localhost:6379

# Feature Flags
FEATURE_AUTH_ENABLED=false           # Default: false (auth disabled for backward compatibility)
FEATURE_SERVICE_ACCOUNTS_ENABLED=true # Only applies when FEATURE_AUTH_ENABLED=true
```

## Authentication Feature Flag

### Overview

The entire authentication system can be toggled on/off via a feature flag. This enables:
- Development environments without authentication overhead
- Gradual rollout of authentication to existing deployments
- Quick disabling if authentication issues arise in production
- Demo/sandbox environments with open access

### Feature Flag Configuration

The authentication feature flag is stored in the database-backed configuration system (v2) and can be managed via:
1. Environment variable (initial bootstrap)
2. Configuration API (`/config/v2/`)
3. Admin UI (Feature Flags tab in Configurations page)

```bash
# Environment variable (bootstrap only, DB value takes precedence)
FEATURE_AUTH_ENABLED=false  # Default: false (auth disabled)
```

```json
// Database configuration (via /config/v2/)
{
  "key": "feature.auth.enabled",
  "value": "true",
  "environment": "production",
  "is_secret": false,
  "description": "Enable user authentication and RBAC"
}
```

### Behavior When Auth is Disabled (`FEATURE_AUTH_ENABLED=false`)

**Backend**:
- All API endpoints are publicly accessible (no JWT validation)
- Permission guards are bypassed (all users have contributor access)
- `/auth/*` endpoints return 503 Service Unavailable
- Audit logging still records requests with `user_id: null`
- Service account API keys are not validated

**Frontend**:
- Login page redirects to main dashboard
- User menu shows "Anonymous User"
- All tabs/modules are visible and accessible
- User Management page is hidden or shows "Auth Disabled" message
- AuthProvider returns anonymous user with full permissions:
  ```typescript
  const ANONYMOUS_USER: User = {
    id: "anonymous",
    email: "anonymous@local",
    display_name: "Anonymous User",
    is_super_admin: false,
    is_active: true,
    effective_permissions: ALL_MODULES.map(m => ({
      module: m,
      access_level: "contributor"
    }))
  };
  ```

### Behavior When Auth is Enabled (`FEATURE_AUTH_ENABLED=true`)

**Backend**:
- All API endpoints require valid JWT or API key
- Permission guards enforce access levels
- Unauthenticated requests return 401 Unauthorized
- Full audit logging with user attribution

**Frontend**:
- Unauthenticated users redirected to login page
- Tab visibility based on user permissions
- User menu shows actual user info
- User Management page available to admins

### Implementation

**Backend Middleware**:
```python
# api/middleware/auth.py
from core.config_v2 import get_config_value

def is_auth_enabled() -> bool:
    """Check if authentication is enabled via feature flag."""
    # Check DB config first, fall back to env var
    db_value = get_config_value("feature.auth.enabled")
    if db_value is not None:
        return db_value.lower() == "true"
    return os.getenv("FEATURE_AUTH_ENABLED", "false").lower() == "true"


async def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
) -> Optional[dict]:
    """Extract and validate user, respecting feature flag."""

    # If auth is disabled, return anonymous user with full permissions
    if not is_auth_enabled():
        return {
            "id": "anonymous",
            "email": "anonymous@local",
            "display_name": "Anonymous User",
            "is_super_admin": False,
            "is_active": True,
            "role": None,
            "groups": [],
            "effective_permissions": [
                {"module": m.value, "access_level": "contributor"}
                for m in Module
            ]
        }

    # Normal authentication flow...
    ...


def require_access(module: Module, level: AccessLevel = AccessLevel.READER):
    """Factory for permission check dependency, respects feature flag."""

    def check_permission(user: dict = Depends(get_current_user)):
        # If auth is disabled, allow all access
        if not is_auth_enabled():
            return user

        # Normal permission check...
        ...

    return check_permission
```

**Frontend Auth Provider**:
```typescript
// components/auth/auth-provider.tsx
export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [authEnabled, setAuthEnabled] = useState<boolean | null>(null);

  useEffect(() => {
    // Check if auth is enabled
    fetch("/api/auth/status")
      .then(res => res.json())
      .then(data => setAuthEnabled(data.enabled))
      .catch(() => setAuthEnabled(false));
  }, []);

  // If auth is disabled, provide anonymous user with full access
  if (authEnabled === false) {
    return (
      <AuthContext.Provider value={{
        user: ANONYMOUS_USER,
        isLoading: false,
        isAuthenticated: true,  // Treat as authenticated for UI purposes
        permissions: new Map(ALL_MODULES.map(m => [m, 'contributor'])),
        login: async () => { throw new Error("Auth disabled"); },
        logout: async () => { /* no-op */ },
        hasAccess: () => true,
        canRead: () => true,
        canWrite: () => true,
        isSuperAdmin: () => false,
        canManageUsers: () => false,  // Hide user management when auth disabled
        canManageConfig: () => true,
        isFullAdmin: () => false,
        authEnabled: false,
      }}>
        {children}
      </AuthContext.Provider>
    );
  }

  // Normal auth provider logic...
  ...
}
```

**Auth Status Endpoint**:
```python
# api/routes/auth.py
@router.get("/auth/status")
def get_auth_status():
    """Check if authentication is enabled."""
    return {
        "enabled": is_auth_enabled(),
        "provider": "supabase" if is_auth_enabled() else None
    }
```

### UI Indicators

When auth is disabled, show visual indicators:
- Yellow banner at top: "Authentication is disabled. All users have full access."
- Configurations page shows auth toggle in Feature Flags tab
- User menu shows "Anonymous" with info icon

### Security Considerations

1. **Production Warning**: Log a warning at startup if auth is disabled in production
2. **Sensitive Operations**: Some operations may still require auth even when disabled:
   - Changing the auth feature flag itself (prevent lockout)
   - Deleting production data
3. **Network Security**: When auth is disabled, rely on network-level security (firewall, VPN)
4. **Audit Trail**: Continue logging all operations even when anonymous

### Testing

```python
# tests/integration/test_auth_feature_flag.py

def test_auth_disabled_allows_anonymous_access(test_client, disable_auth):
    """When auth is disabled, endpoints should be accessible without token."""
    response = test_client.get("/tables")
    assert response.status_code == 200


def test_auth_disabled_returns_anonymous_user(test_client, disable_auth):
    """When auth is disabled, /auth/me returns anonymous user."""
    response = test_client.get("/auth/me")
    assert response.status_code == 200
    assert response.json()["user"]["id"] == "anonymous"


def test_auth_enabled_requires_token(test_client, enable_auth):
    """When auth is enabled, endpoints require valid token."""
    response = test_client.get("/tables")
    assert response.status_code == 401


def test_auth_toggle_via_config_api(test_client, admin_token):
    """Auth can be toggled via config API."""
    # Disable auth
    response = test_client.put(
        "/config/v2/feature.auth.enabled",
        json={"value": "false"},
        headers={"Authorization": f"Bearer {admin_token}"}
    )
    assert response.status_code == 200

    # Verify auth is disabled
    response = test_client.get("/auth/status")
    assert response.json()["enabled"] == False
```

## Migration Strategy

For existing deployments without authentication:

1. **Feature Flag**: Add `FEATURE_AUTH_ENABLED` flag (default: false)
2. **Parallel Mode**: Run with auth optional during migration
3. **Admin Bootstrap**: First user to login becomes admin
4. **Gradual Rollout**: Enable auth per-environment
5. **Fallback**: Ability to disable auth if issues arise

## Design Decisions Made

### 1. Groups Have Explicit Permissions (Not Role Inheritance)
**Decision**: Groups have their own `group_permissions` table instead of inheriting from a `role_id`.

**Rationale**:
- Roles define common personas (Data Engineer, Business Analyst, etc.)
- Groups define team capabilities that may not match any predefined role
- Allows "Platform Admins" group without creating an "Admin" role
- Prevents confusion about whether role or group permissions apply

### 2. Admin as Granular Permissions
**Decision**: Replace single `is_admin` boolean with granular approach:
- `is_super_admin`: Full system override (emergency access, use sparingly)
- `user_management` module: Contributor = can manage users, groups, roles
- `configurations` module: Contributor = can manage system settings

**Rationale**:
- Enables partial admins (User Support can manage users but not config)
- Provides audit trail via group membership
- Easier bulk admin management via groups
- Aligns with principle of least privilege

### 3. Permission Resolution: Highest Wins
**Decision**: Combine all permission sources, take highest level.

**Sources**:
1. Super admin override (contributor to all)
2. User's direct role permissions
3. Each group's explicit permissions

**Rationale**:
- Simple and predictable model
- No complex inheritance chains
- Easy to debug with permission sources API

## Open Questions

1. Should we support OAuth providers (Google, GitHub) in addition to email/password?
2. Do we need MFA support in the initial release?
3. Should service accounts have IP allowlisting?
4. Do we need team/organization hierarchy above groups?
5. Should permissions be cacheable in Redis for performance?
6. Should there be a "read-only super admin" for audit purposes?

## Related Documents

- `workload-scheduler.md` - Scheduler will need service account support
- `wrangling-visual-pipeline.md` - Pipelines may be owned by users
- `CLAUDE.md` - Platform architecture overview
