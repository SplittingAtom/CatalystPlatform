# Group-Based Role Assignment (GBAC) Implementation Specification

**Status:** Implemented
**Date:** 2026-01-25
**Implemented:** 2026-01-26
**Based On:** [User Management Architecture Analysis](../../agent-reports/user-management-analysis.md)

---

## 1. Overview

This specification details the implementation of Group-Based Access Control (GBAC) for Catalyst, where users inherit roles through group membership rather than direct assignment. This enables enterprise IdP integration via SCIM and OIDC/SAML group claims.

### 1.1 Goals

1. Enable role assignment through groups (users inherit roles from their groups)
2. Preserve backward compatibility with existing direct role assignment
3. Prepare for future IdP integration (SCIM, OIDC group claims)
4. Maintain existing permission override mechanism (groups can still add extra permissions)

### 1.2 Scope

- **In Scope (Phase 1):** Schema changes, API updates, permission resolution, UI changes
- **Out of Scope:** SCIM endpoints, IdP configuration UI, automated group sync

---

## 2. Database Schema Changes

### 2.1 Migration Script

**File:** `docker/supabase/init/04-gbac-migration.sql`

```sql
-- ============================================================================
-- GBAC Migration: Add role_id to groups and IdP metadata columns
-- ============================================================================

-- Add role_id to groups table
ALTER TABLE groups ADD COLUMN IF NOT EXISTS role_id UUID REFERENCES roles(id) ON DELETE SET NULL;

-- Add IdP metadata columns for future SCIM integration
ALTER TABLE groups ADD COLUMN IF NOT EXISTS idp_id VARCHAR(255);
ALTER TABLE groups ADD COLUMN IF NOT EXISTS idp_source VARCHAR(100);
ALTER TABLE groups ADD COLUMN IF NOT EXISTS is_idp_managed BOOLEAN DEFAULT FALSE;

ALTER TABLE users ADD COLUMN IF NOT EXISTS idp_id VARCHAR(255);
ALTER TABLE users ADD COLUMN IF NOT EXISTS idp_source VARCHAR(100);

-- Indexes for new columns
CREATE INDEX IF NOT EXISTS idx_groups_role_id ON groups(role_id);
CREATE INDEX IF NOT EXISTS idx_groups_idp_id ON groups(idp_id);
CREATE INDEX IF NOT EXISTS idx_users_idp_id ON users(idp_id);

-- Add new audit event types for GBAC
-- Note: PostgreSQL requires ALTER TYPE ... ADD VALUE to be outside transactions
-- These will be added via separate migration or manually
-- ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'group_role_assigned';
-- ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'group_role_removed';
-- ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'user_group_sync';
-- ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'group_sync_from_idp';

-- Update table comments
COMMENT ON COLUMN groups.role_id IS 'Optional role assigned to this group. Members inherit this role''s permissions.';
COMMENT ON COLUMN groups.idp_id IS 'External IdP identifier for this group (for SCIM sync)';
COMMENT ON COLUMN groups.idp_source IS 'Source IdP name (e.g., "azure_ad", "okta")';
COMMENT ON COLUMN groups.is_idp_managed IS 'If TRUE, membership is managed by IdP (read-only in Catalyst)';
COMMENT ON COLUMN users.idp_id IS 'External IdP identifier for this user (for SCIM sync)';
COMMENT ON COLUMN users.idp_source IS 'Source IdP name (e.g., "azure_ad", "okta")';
```

### 2.2 Default Groups Seed Data

**File:** `docker/supabase/init/05-gbac-seed-groups.sql`

```sql
-- ============================================================================
-- Default Groups with Role Assignments
-- Run after roles are seeded (01-catalyst-app-schema.sql)
-- ============================================================================

-- Core role-based groups
INSERT INTO groups (id, name, description, role_id, created_at, updated_at) VALUES
('b0000001-0000-0000-0000-000000000001', 'Platform Administrators',
 'Full platform access including user management. Members should have is_super_admin=true.',
 NULL, NOW(), NOW()),

('b0000001-0000-0000-0000-000000000002', 'Data Engineers',
 'Build and maintain data pipelines, manage catalog and ingestion.',
 'a0000001-0000-0000-0000-000000000001', NOW(), NOW()),

('b0000001-0000-0000-0000-000000000003', 'Business Analysts',
 'Create dashboards, run queries, and explore data.',
 'a0000001-0000-0000-0000-000000000002', NOW(), NOW()),

('b0000001-0000-0000-0000-000000000004', 'Data Scientists',
 'Data exploration, transformation, and analysis.',
 'a0000001-0000-0000-0000-000000000003', NOW(), NOW()),

('b0000001-0000-0000-0000-000000000005', 'Viewers',
 'Read-only access to catalog, queries, and dashboards. Default group for new users.',
 'a0000001-0000-0000-0000-000000000004', NOW(), NOW())
ON CONFLICT (id) DO UPDATE SET
  role_id = EXCLUDED.role_id,
  description = EXCLUDED.description,
  updated_at = NOW();

-- Extended specialized groups with permission overrides
INSERT INTO groups (id, name, description, role_id, created_at, updated_at) VALUES
('b0000001-0000-0000-0000-000000000010', 'Scheduler Operators',
 'Operations team managing scheduled jobs.',
 'a0000001-0000-0000-0000-000000000004', NOW(), NOW()),

('b0000001-0000-0000-0000-000000000011', 'Log Auditors',
 'Compliance and audit team with log access.',
 'a0000001-0000-0000-0000-000000000004', NOW(), NOW()),

('b0000001-0000-0000-0000-000000000012', 'Config Managers',
 'Platform configuration management team.',
 'a0000001-0000-0000-0000-000000000004', NOW(), NOW())
ON CONFLICT (id) DO UPDATE SET
  role_id = EXCLUDED.role_id,
  description = EXCLUDED.description,
  updated_at = NOW();

-- Permission overrides for extended groups
INSERT INTO group_permissions (group_id, module, access, created_at, updated_at) VALUES
-- Scheduler Operators: +scheduler:contributor
('b0000001-0000-0000-0000-000000000010', 'scheduler', 'contributor', NOW(), NOW()),

-- Log Auditors: +logs:reader
('b0000001-0000-0000-0000-000000000011', 'logs', 'reader', NOW(), NOW()),

-- Config Managers: +configurations:contributor
('b0000001-0000-0000-0000-000000000012', 'configurations', 'contributor', NOW(), NOW())
ON CONFLICT (group_id, module) DO UPDATE SET
  access = EXCLUDED.access,
  updated_at = NOW();
```

### 2.3 Update get_effective_permission Function

**File:** Update in `docker/supabase/init/01-catalyst-app-schema.sql` or migration

```sql
-- Updated permission resolution function that includes group roles
CREATE OR REPLACE FUNCTION get_effective_permission(p_user_id UUID, p_module module_type)
RETURNS access_level AS $$
DECLARE
    v_is_super_admin BOOLEAN;
    v_user_role_access access_level;
    v_max_group_role_access access_level;
    v_max_group_override_access access_level;
    v_effective access_level;
BEGIN
    -- Check super admin
    SELECT is_super_admin INTO v_is_super_admin
    FROM users WHERE id = p_user_id;

    IF v_is_super_admin THEN
        RETURN 'contributor'::access_level;
    END IF;

    -- 1. Get user's direct role permissions (deprecated, for backward compatibility)
    SELECT rp.access INTO v_user_role_access
    FROM users u
    JOIN role_permissions rp ON rp.role_id = u.role_id
    WHERE u.id = p_user_id AND rp.module = p_module;

    -- 2. Get max permissions from group roles (NEW)
    SELECT MAX(rp.access) INTO v_max_group_role_access
    FROM user_groups ug
    JOIN groups g ON g.id = ug.group_id
    JOIN role_permissions rp ON rp.role_id = g.role_id
    WHERE ug.user_id = p_user_id AND rp.module = p_module;

    -- 3. Get max group-specific permission overrides
    SELECT MAX(gp.access) INTO v_max_group_override_access
    FROM user_groups ug
    JOIN group_permissions gp ON gp.group_id = ug.group_id
    WHERE ug.user_id = p_user_id AND gp.module = p_module;

    -- Effective = MAX of all three sources
    v_effective := GREATEST(
        COALESCE(v_user_role_access, 'none'::access_level),
        COALESCE(v_max_group_role_access, 'none'::access_level),
        COALESCE(v_max_group_override_access, 'none'::access_level)
    );

    RETURN v_effective;
END;
$$ LANGUAGE plpgsql;
```

---

## 3. Backend Changes

### 3.1 Model Updates

**File:** `models/auth.py`

```python
# Add to AuditEventType enum
class AuditEventType(str, Enum):
    # ... existing events ...

    # GBAC events
    GROUP_ROLE_ASSIGNED = "group_role_assigned"
    GROUP_ROLE_REMOVED = "group_role_removed"
    USER_GROUP_SYNC = "user_group_sync"
    GROUP_SYNC_FROM_IDP = "group_sync_from_idp"


# Update GroupBase to include role_id
class GroupBase(BaseModel):
    """Base group model with common fields."""
    name: str = Field(..., min_length=2, max_length=100)
    description: Optional[str] = None


# Update GroupCreate to include role_id
class GroupCreate(GroupBase):
    """Request model for creating a group."""
    role_id: Optional[UUID] = None  # NEW: Assign a role to this group
    permissions: list[Permission] = []  # Override permissions
    user_ids: list[UUID] = []


# Update GroupUpdate to include role_id
class GroupUpdate(BaseModel):
    """Request model for updating a group."""
    name: Optional[str] = Field(None, min_length=2, max_length=100)
    description: Optional[str] = None
    role_id: Optional[UUID] = None  # NEW: Can be explicitly set to None to remove
    permissions: Optional[list[Permission]] = None
    user_ids: Optional[list[UUID]] = None


# Update GroupSummary to include role info
class GroupSummary(GroupBase):
    """Minimal group representation."""
    id: UUID
    role_id: Optional[UUID] = None  # NEW
    role_name: Optional[str] = None  # NEW
    created_at: datetime

    class Config:
        from_attributes = True


# Update Group to include full role info
class Group(GroupBase):
    """Full group response model."""
    id: UUID
    role_id: Optional[UUID] = None  # NEW
    role: Optional[Role] = None  # NEW: Full role object
    permissions: list[Permission] = []  # Override permissions
    members: list[UserSummary] = []
    is_idp_managed: bool = False  # NEW
    idp_source: Optional[str] = None  # NEW
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True
```

### 3.2 Permission Resolution Update

**File:** `core/permissions.py`

```python
"""Permission resolution and access control for Catalyst Data Platform."""

from uuid import UUID

from models.auth import (
    AccessLevel,
    CurrentUser,
    Module,
    Permission,
    PermissionMatrix,
    Role,
)


def calculate_effective_permissions(
    user_role_permissions: list[Permission],
    group_roles: list[Role | None],  # NEW: Roles from groups
    group_override_permissions: list[list[Permission]],  # Renamed for clarity
    is_super_admin: bool = False,
) -> PermissionMatrix:
    """
    Calculate effective permissions for a user.

    Resolution order (maximum wins):
    1. Super admin -> all CONTRIBUTOR
    2. User's direct role permissions (deprecated, for backward compatibility)
    3. Permissions from group roles (NEW - primary mechanism)
    4. Group-specific permission overrides

    Args:
        user_role_permissions: Permissions from user's direct role (deprecated)
        group_roles: List of Role objects from each group (can contain None)
        group_override_permissions: List of override permission lists from each group
        is_super_admin: Whether the user is a super admin

    Returns:
        PermissionMatrix with effective access levels
    """
    if is_super_admin:
        return PermissionMatrix(
            catalog=AccessLevel.CONTRIBUTOR,
            ingestion=AccessLevel.CONTRIBUTOR,
            wrangling=AccessLevel.CONTRIBUTOR,
            query=AccessLevel.CONTRIBUTOR,
            bi=AccessLevel.CONTRIBUTOR,
            logs=AccessLevel.CONTRIBUTOR,
            scheduler=AccessLevel.CONTRIBUTOR,
            configurations=AccessLevel.CONTRIBUTOR,
            user_management=AccessLevel.CONTRIBUTOR,
        )

    # Initialize with no access
    effective: dict[Module, AccessLevel] = {module: AccessLevel.NONE for module in Module}

    # 1. Apply user's direct role permissions (deprecated, backward compat)
    for perm in user_role_permissions:
        if perm.access > effective[perm.module]:
            effective[perm.module] = perm.access

    # 2. Apply group roles (NEW - primary mechanism)
    for group_role in group_roles:
        if group_role:
            for perm in group_role.permissions:
                if perm.access > effective[perm.module]:
                    effective[perm.module] = perm.access

    # 3. Apply group-specific permission overrides
    for group_perms in group_override_permissions:
        for perm in group_perms:
            if perm.access > effective[perm.module]:
                effective[perm.module] = perm.access

    return PermissionMatrix(
        catalog=effective[Module.CATALOG],
        ingestion=effective[Module.INGESTION],
        wrangling=effective[Module.WRANGLING],
        query=effective[Module.QUERY],
        bi=effective[Module.BI],
        logs=effective[Module.LOGS],
        scheduler=effective[Module.SCHEDULER],
        configurations=effective[Module.CONFIGURATIONS],
        user_management=effective[Module.USER_MANAGEMENT],
    )


# Backward compatibility wrapper
def calculate_effective_permissions_legacy(
    role_permissions: list[Permission],
    group_permissions: list[list[Permission]],
    is_super_admin: bool = False,
) -> PermissionMatrix:
    """Legacy wrapper for backward compatibility."""
    return calculate_effective_permissions(
        user_role_permissions=role_permissions,
        group_roles=[],  # No group roles in legacy mode
        group_override_permissions=group_permissions,
        is_super_admin=is_super_admin,
    )
```

### 3.3 Auth Repository Updates

**File:** `core/auth_repository.py`

Update the following methods:

#### 3.3.1 Update `_build_user` method

```python
def _build_user(self, cursor: RealDictCursor, row: dict) -> User:
    """Build a User model from a database row."""
    # Get user's direct role (deprecated, for backward compat)
    role = None
    user_role_permissions: list[Permission] = []
    if row["role_id"]:
        role = self.get_role(row["role_id"])
        if role:
            user_role_permissions = role.permissions

    # Get groups with their roles
    cursor.execute(
        """
        SELECT g.id, g.name, g.description, g.role_id, g.is_idp_managed,
               g.idp_source, g.created_at, r.name as role_name
        FROM public.groups g
        JOIN public.user_groups ug ON ug.group_id = g.id
        LEFT JOIN public.roles r ON r.id = g.role_id
        WHERE ug.user_id = %s
        """,
        (str(row["id"]),),
    )

    groups: list[GroupSummary] = []
    group_roles: list[Role | None] = []
    group_override_permissions: list[list[Permission]] = []

    for g in cursor.fetchall():
        groups.append(GroupSummary(
            id=g["id"],
            name=g["name"],
            description=g["description"],
            role_id=g["role_id"],
            role_name=g["role_name"],
            created_at=g["created_at"],
        ))

        # Get group's role if it has one
        if g["role_id"]:
            group_role = self.get_role(g["role_id"])
            group_roles.append(group_role)
        else:
            group_roles.append(None)

        # Get group's override permissions
        group_override_permissions.append(self._get_group_permissions(cursor, g["id"]))

    # Calculate effective permissions with new GBAC model
    effective_permissions = calculate_effective_permissions(
        user_role_permissions=user_role_permissions,
        group_roles=group_roles,
        group_override_permissions=group_override_permissions,
        is_super_admin=row["is_super_admin"],
    )

    return User(
        id=row["id"],
        supabase_id=row["supabase_id"],
        email=row["email"],
        display_name=row["display_name"],
        role_id=row["role_id"],
        role=role,
        is_active=row["is_active"],
        is_super_admin=row["is_super_admin"],
        last_login_at=row["last_login_at"],
        groups=groups,
        effective_permissions=effective_permissions,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )
```

#### 3.3.2 Update `get_group` method

```python
def get_group(self, group_id: UUID) -> Optional[Group]:
    """Get a group by ID."""
    with self._get_cursor() as cursor:
        cursor.execute(
            """
            SELECT g.id, g.name, g.description, g.role_id, g.is_idp_managed,
                   g.idp_source, g.created_at, g.updated_at
            FROM public.groups g
            WHERE g.id = %s
            """,
            (str(group_id),),
        )
        row = cursor.fetchone()
        if not row:
            return None

        # Get the group's role if assigned
        role = None
        if row["role_id"]:
            role = self.get_role(row["role_id"])

        # Get override permissions
        permissions = self._get_group_permissions(cursor, group_id)

        # Get members
        cursor.execute(
            """
            SELECT u.id, u.email, u.display_name, u.is_active, u.is_super_admin,
                   u.created_at, r.name as role_name
            FROM public.users u
            JOIN public.user_groups ug ON ug.user_id = u.id
            LEFT JOIN public.roles r ON r.id = u.role_id
            WHERE ug.group_id = %s
            """,
            (str(group_id),),
        )
        members = [
            UserSummary(
                id=m["id"],
                email=m["email"],
                display_name=m["display_name"],
                is_active=m["is_active"],
                is_super_admin=m["is_super_admin"],
                role_name=m["role_name"],
                created_at=m["created_at"],
            )
            for m in cursor.fetchall()
        ]

        return Group(
            id=row["id"],
            name=row["name"],
            description=row["description"],
            role_id=row["role_id"],
            role=role,
            permissions=permissions,
            members=members,
            is_idp_managed=row["is_idp_managed"] or False,
            idp_source=row["idp_source"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
```

#### 3.3.3 Update `get_all_groups` method

```python
def get_all_groups(self) -> list[GroupSummary]:
    """Get all groups."""
    with self._get_cursor() as cursor:
        cursor.execute(
            """
            SELECT g.id, g.name, g.description, g.role_id, g.created_at,
                   r.name as role_name
            FROM public.groups g
            LEFT JOIN public.roles r ON r.id = g.role_id
            ORDER BY g.name
            """
        )
        return [
            GroupSummary(
                id=row["id"],
                name=row["name"],
                description=row["description"],
                role_id=row["role_id"],
                role_name=row["role_name"],
                created_at=row["created_at"],
            )
            for row in cursor.fetchall()
        ]
```

#### 3.3.4 Update `create_group` method

```python
def create_group(self, group: GroupCreate, actor_id: Optional[UUID] = None) -> Group:
    """Create a new group."""
    with self._get_cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO public.groups (name, description, role_id)
            VALUES (%s, %s, %s)
            RETURNING id
            """,
            (group.name, group.description, str(group.role_id) if group.role_id else None),
        )
        group_id = cursor.fetchone()["id"]

        # Insert override permissions
        for perm in group.permissions:
            cursor.execute(
                """
                INSERT INTO public.group_permissions (group_id, module, access)
                VALUES (%s, %s, %s)
                """,
                (str(group_id), perm.module.value, perm.access.value),
            )

        # Add members
        for user_id in group.user_ids:
            cursor.execute(
                "INSERT INTO public.user_groups (user_id, group_id) VALUES (%s, %s)",
                (str(user_id), str(group_id)),
            )

        self._log_audit(
            cursor,
            AuditEventType.GROUP_CREATED,
            user_id=actor_id,
            details={
                "group_name": group.name,
                "role_id": str(group.role_id) if group.role_id else None,
            },
        )

    return self.get_group(group_id)  # type: ignore
```

#### 3.3.5 Update `update_group` method

```python
def update_group(
    self,
    group_id: UUID,
    update: GroupUpdate,
    actor_id: Optional[UUID] = None,
) -> Optional[Group]:
    """Update a group."""
    with self._get_cursor() as cursor:
        # Get current state for audit
        cursor.execute(
            "SELECT name, role_id FROM public.groups WHERE id = %s",
            (str(group_id),),
        )
        current = cursor.fetchone()
        if not current:
            return None

        old_role_id = current["role_id"]

        updates = []
        params = []

        if update.name is not None:
            updates.append("name = %s")
            params.append(update.name)
        if update.description is not None:
            updates.append("description = %s")
            params.append(update.description)

        # Handle role_id update (can be set to None explicitly)
        if "role_id" in update.model_fields_set:
            updates.append("role_id = %s")
            params.append(str(update.role_id) if update.role_id else None)

        if updates:
            params.append(str(group_id))
            cursor.execute(
                f"UPDATE public.groups SET {', '.join(updates)} WHERE id = %s",
                params,
            )

        # Update override permissions
        if update.permissions is not None:
            cursor.execute(
                "DELETE FROM public.group_permissions WHERE group_id = %s",
                (str(group_id),),
            )
            for perm in update.permissions:
                cursor.execute(
                    """
                    INSERT INTO public.group_permissions (group_id, module, access)
                    VALUES (%s, %s, %s)
                    """,
                    (str(group_id), perm.module.value, perm.access.value),
                )

        # Update members
        if update.user_ids is not None:
            cursor.execute(
                "DELETE FROM public.user_groups WHERE group_id = %s",
                (str(group_id),),
            )
            for user_id in update.user_ids:
                cursor.execute(
                    "INSERT INTO public.user_groups (user_id, group_id) VALUES (%s, %s)",
                    (str(user_id), str(group_id)),
                )

        # Log role change if applicable
        new_role_id = update.role_id if "role_id" in update.model_fields_set else old_role_id
        if old_role_id != new_role_id:
            if new_role_id:
                self._log_audit(
                    cursor,
                    AuditEventType.GROUP_ROLE_ASSIGNED,
                    user_id=actor_id,
                    details={
                        "group_id": str(group_id),
                        "old_role_id": str(old_role_id) if old_role_id else None,
                        "new_role_id": str(new_role_id),
                    },
                )
            else:
                self._log_audit(
                    cursor,
                    AuditEventType.GROUP_ROLE_REMOVED,
                    user_id=actor_id,
                    details={
                        "group_id": str(group_id),
                        "old_role_id": str(old_role_id) if old_role_id else None,
                    },
                )
        else:
            self._log_audit(
                cursor,
                AuditEventType.GROUP_UPDATED,
                user_id=actor_id,
                details={"group_id": str(group_id)},
            )

    return self.get_group(group_id)
```

---

## 4. API Changes

### 4.1 Groups Endpoint Updates

**File:** `api/routes/groups.py`

The API endpoints don't need structural changes since they use Pydantic models, but ensure the responses include the new fields:

```python
# No changes needed to endpoint signatures
# The updated GroupCreate, GroupUpdate, Group models handle the new fields

# Example response with role assignment:
# GET /groups/b0000001-0000-0000-0000-000000000002
{
  "id": "b0000001-0000-0000-0000-000000000002",
  "name": "Data Engineers",
  "description": "Build and maintain data pipelines",
  "role_id": "a0000001-0000-0000-0000-000000000001",
  "role": {
    "id": "a0000001-0000-0000-0000-000000000001",
    "name": "Data Engineer",
    "permissions": [
      {"module": "catalog", "access": "contributor"},
      {"module": "ingestion", "access": "contributor"},
      ...
    ]
  },
  "permissions": [],  // Override permissions (empty = use role only)
  "members": [...],
  "is_idp_managed": false,
  "idp_source": null,
  "created_at": "2026-01-25T10:00:00Z",
  "updated_at": "2026-01-25T10:00:00Z"
}
```

### 4.2 Add Role Validation

**File:** `api/routes/groups.py`

Add role_id validation to create and update endpoints:

```python
@router.post("", response_model=Group)
async def create_group(
    group_data: GroupCreate,
    current_user: CurrentUser = Depends(require_user_management),
):
    """Create a new group."""
    auth_repo = _get_auth_repository()

    # Validate role_id if provided
    if group_data.role_id:
        role = auth_repo.get_role(group_data.role_id)
        if not role:
            raise HTTPException(
                status_code=400,
                detail=f"Role not found: {group_data.role_id}",
            )

    # ... rest of existing validation ...


@router.put("/{group_id}", response_model=Group)
async def update_group(
    group_id: UUID,
    update: GroupUpdate,
    current_user: CurrentUser = Depends(require_user_management),
):
    """Update a group."""
    auth_repo = _get_auth_repository()

    # Validate role_id if provided
    if update.role_id:
        role = auth_repo.get_role(update.role_id)
        if not role:
            raise HTTPException(
                status_code=400,
                detail=f"Role not found: {update.role_id}",
            )

    # ... rest of existing validation ...
```

---

## 5. UI Changes

### 5.1 Group Form Updates

**File:** `ui/src/components/user-management/group-form.tsx`

Add role selector to the group form:

```tsx
interface GroupFormProps {
  group?: Group;
  roles: Role[];  // Add roles prop
  onSubmit: (data: GroupFormData) => void;
  onCancel: () => void;
}

interface GroupFormData {
  name: string;
  description?: string;
  role_id?: string;  // NEW
  permissions: Permission[];
  user_ids: string[];
}

export function GroupForm({ group, roles, onSubmit, onCancel }: GroupFormProps) {
  const [formData, setFormData] = useState<GroupFormData>({
    name: group?.name || '',
    description: group?.description || '',
    role_id: group?.role_id || undefined,
    permissions: group?.permissions || [],
    user_ids: group?.members?.map(m => m.id) || [],
  });

  return (
    <form onSubmit={handleSubmit}>
      {/* Name field */}
      <div>
        <Label>Name</Label>
        <Input value={formData.name} onChange={...} />
      </div>

      {/* Description field */}
      <div>
        <Label>Description</Label>
        <Textarea value={formData.description} onChange={...} />
      </div>

      {/* NEW: Role Assignment */}
      <div className="space-y-2">
        <Label>Role Assignment</Label>
        <p className="text-sm text-muted-foreground">
          Assign a role to this group. Members will inherit the role's permissions.
        </p>
        <Select
          value={formData.role_id || 'none'}
          onValueChange={(value) => setFormData(prev => ({
            ...prev,
            role_id: value === 'none' ? undefined : value
          }))}
        >
          <SelectTrigger>
            <SelectValue placeholder="Select a role (optional)" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="none">No role (custom permissions only)</SelectItem>
            {roles.map(role => (
              <SelectItem key={role.id} value={role.id}>
                {role.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      {/* Permission Overrides */}
      <div className="space-y-2">
        <Label>Permission Overrides</Label>
        <p className="text-sm text-muted-foreground">
          {formData.role_id
            ? "Add additional permissions beyond the assigned role:"
            : "Define custom permissions for this group:"}
        </p>
        <PermissionGrid
          permissions={formData.permissions}
          onChange={(perms) => setFormData(prev => ({ ...prev, permissions: perms }))}
        />
      </div>

      {/* IdP Managed indicator */}
      {group?.is_idp_managed && (
        <Alert>
          <AlertCircle className="h-4 w-4" />
          <AlertDescription>
            This group is managed by {group.idp_source || 'an external IdP'}.
            Member changes will be overwritten on next sync.
          </AlertDescription>
        </Alert>
      )}

      {/* Members picker */}
      <div>
        <Label>Members</Label>
        <UserPicker
          selectedIds={formData.user_ids}
          onChange={(ids) => setFormData(prev => ({ ...prev, user_ids: ids }))}
          disabled={group?.is_idp_managed}
        />
      </div>

      {/* Actions */}
      <div className="flex gap-2">
        <Button type="button" variant="outline" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit">
          {group ? 'Update Group' : 'Create Group'}
        </Button>
      </div>
    </form>
  );
}
```

### 5.2 User Permission View

**File:** `ui/src/components/user-management/user-permissions-view.tsx`

Show permission sources clearly:

```tsx
interface UserPermissionsViewProps {
  user: User;
}

export function UserPermissionsView({ user }: UserPermissionsViewProps) {
  // Build permission source map
  const permissionSources = useMemo(() => {
    const sources: Record<string, { access: string; source: string }> = {};

    // Direct role (deprecated)
    if (user.role) {
      user.role.permissions.forEach(p => {
        sources[p.module] = { access: p.access, source: `${user.role.name} (direct role)` };
      });
    }

    // Group roles
    user.groups.forEach(group => {
      if (group.role_name) {
        // Would need to fetch group's role permissions
        // For now, show group name
      }
    });

    return sources;
  }, [user]);

  return (
    <div className="space-y-4">
      {/* Group Memberships */}
      <div>
        <h3 className="font-semibold">Group Memberships</h3>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Group</TableHead>
              <TableHead>Role</TableHead>
              <TableHead>Source</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {user.groups.map(group => (
              <TableRow key={group.id}>
                <TableCell>{group.name}</TableCell>
                <TableCell>{group.role_name || 'Custom permissions'}</TableCell>
                <TableCell>
                  <Badge variant="outline">
                    {group.idp_source || 'Manual'}
                  </Badge>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>

      {/* Effective Permissions */}
      <div>
        <h3 className="font-semibold">Effective Permissions</h3>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Module</TableHead>
              <TableHead>Access</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {Object.entries(user.effective_permissions).map(([module, access]) => (
              <TableRow key={module}>
                <TableCell className="capitalize">{module.replace('_', ' ')}</TableCell>
                <TableCell>
                  <Badge variant={
                    access === 'contributor' ? 'default' :
                    access === 'reader' ? 'secondary' : 'outline'
                  }>
                    {access}
                  </Badge>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}
```

### 5.3 TypeScript Type Updates

**File:** `ui/src/types/auth.ts`

```typescript
export interface GroupSummary {
  id: string;
  name: string;
  description?: string;
  role_id?: string;      // NEW
  role_name?: string;    // NEW
  created_at: string;
}

export interface Group extends GroupSummary {
  role?: Role;           // NEW: Full role object
  permissions: Permission[];
  members: UserSummary[];
  is_idp_managed: boolean;  // NEW
  idp_source?: string;      // NEW
  updated_at: string;
}

export interface GroupCreate {
  name: string;
  description?: string;
  role_id?: string;      // NEW
  permissions: Permission[];
  user_ids: string[];
}

export interface GroupUpdate {
  name?: string;
  description?: string;
  role_id?: string | null;  // NEW: null to explicitly remove
  permissions?: Permission[];
  user_ids?: string[];
}
```

---

## 6. Migration Strategy

### 6.1 Phase 1: Schema Extension (Non-Breaking) ✅ Complete

1. ✅ Run `04-gbac-migration.sql` to add new columns
2. ✅ Run `05-gbac-seed-groups.sql` to create default groups with roles
3. ✅ Deploy backend changes (new fields are optional)
4. ✅ Deploy UI changes (role selector in group form)

### 6.2 Phase 2: Migrate Existing Users ✅ Complete

Run this migration script to add users to role-matching groups:

```sql
-- Add users to groups matching their current direct role
INSERT INTO user_groups (user_id, group_id, created_at)
SELECT
  u.id,
  g.id,
  NOW()
FROM users u
JOIN groups g ON g.role_id = u.role_id
WHERE u.role_id IS NOT NULL
  AND u.is_active = TRUE
  AND NOT EXISTS (
    SELECT 1 FROM user_groups ug
    WHERE ug.user_id = u.id AND ug.group_id = g.id
  );
```

### 6.3 Phase 3: Deprecation (Future - Not Started)

1. Add deprecation warning when `role_id` is set directly on users
2. Add feature flag `ENABLE_DIRECT_ROLE_ASSIGNMENT` (default: true)
3. Update documentation to recommend group-based assignment
4. Eventually remove direct role assignment support

> **Note:** Direct user role assignment is preserved for backward compatibility. Group-based assignment is now the recommended approach.

---

## 7. Testing Requirements

### 7.1 Unit Tests

- [x] `calculate_effective_permissions` with group roles
- [x] `calculate_effective_permissions` with mixed sources (user role + group roles + overrides)
- [x] Group CRUD with role_id
- [ ] Permission resolution with IdP-managed groups (deferred to IdP integration phase)

### 7.2 Integration Tests

- [x] Create group with role assignment
- [x] Update group role assignment
- [x] User permissions recalculated after group role change
- [x] API validation for invalid role_id

### 7.3 E2E Tests

- [x] Group form with role selector
- [ ] User permission view shows correct sources (nice-to-have)
- [ ] IdP-managed group shows read-only indicator (deferred to IdP integration phase)

---

## 8. Security Considerations

1. **Privilege Escalation Prevention:** Only `user_management:contributor` can modify group membership and role assignments
2. **Audit Logging:** All role assignments logged with `GROUP_ROLE_ASSIGNED` / `GROUP_ROLE_REMOVED` events
3. **IdP Trust:** Roles are managed exclusively within Catalyst; IdP can only sync group membership, not role definitions

---

## 9. Acceptance Criteria

- [x] Groups can have an optional `role_id` that members inherit
- [x] Permission resolution includes: user's direct role + group roles + group overrides
- [x] Group form includes role selector in UI
- [x] Default groups created with appropriate role assignments
- [x] Existing users can be migrated to role-matching groups
- [x] Audit log captures role assignment changes
- [x] API validates role_id on group create/update
- [x] Documentation updated with new permission model
