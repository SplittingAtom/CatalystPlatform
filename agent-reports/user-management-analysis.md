# User Management Architecture Analysis

**Date:** 2026-01-25
**Analyst:** Claude Opus 4.5
**Scope:** Group-Based Role Assignment Model for IdP Integration

---

## Executive Summary

This analysis evaluates the proposal to transition from direct user-role assignment to a group-based role assignment model where users inherit roles through group membership. This approach aligns with enterprise Identity Provider (IdP) best practices and will significantly improve scalability for corporate IdP integrations.

**Recommendation:** Adopt a hybrid Group-Based Access Control (GBAC) model that assigns roles to groups while preserving direct role assignment for edge cases. This provides IdP compatibility, operational simplicity, and enterprise scalability.

---

## 1. Current State Analysis

### 1.1 Database Schema Overview

| Table | Purpose | Key Relationships |
|-------|---------|-------------------|
| `users` | User accounts | `role_id` → `roles` (1:1) |
| `roles` | Permission templates | — |
| `role_permissions` | Module-level access | `role_id` → `roles` |
| `groups` | User groupings | — |
| `group_permissions` | Additional access grants | `group_id` → `groups` |
| `user_groups` | Membership junction | `user_id` → `users`, `group_id` → `groups` |

### 1.2 Current Permission Model

```
┌─────────────────────────────────────────────────────────────┐
│                     Permission Resolution                    │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│   User ──────► Role (1:1) ──────► Role Permissions         │
│     │                                    │                  │
│     │                                    ▼                  │
│     │                              ┌──────────┐            │
│     │                              │ MAXIMUM  │            │
│     └──────► Groups (M:M) ─────►  │  ACCESS  │ = Effective │
│                    │               │  LEVEL   │   Permissions│
│                    ▼               └──────────┘            │
│            Group Permissions                                │
│                                                             │
└─────────────────────────────────────────────────────────────┘
```

**Current Characteristics:**

1. **Direct Role Assignment**: Each user has exactly one role via `users.role_id`
2. **Additive Groups**: Groups provide supplementary permissions beyond the role
3. **Maximum Wins**: Effective permission = MAX(role_access, group_access) per module
4. **9 Modules**: `catalog`, `ingestion`, `wrangling`, `query`, `bi`, `logs`, `scheduler`, `configurations`, `user_management`
5. **3 Access Levels**: `none`, `reader`, `contributor`

### 1.3 Current Limitations

| Issue | Impact | IdP Compatibility |
|-------|--------|-------------------|
| **Direct role assignment** | Requires per-user role configuration | IdPs typically sync group membership, not individual role assignments |
| **Dual permission sources** | Role + Groups both define permissions, creating complexity | IdP group claims map naturally to groups, but role sync requires custom logic |
| **No role-to-group mapping** | Groups add permissions but don't inherit role templates | Cannot use IdP groups to assign standard role bundles |
| **Manual user provisioning** | Users created individually or on first login | JIT provisioning works, but role assignment is manual |

---

## 2. Proposed Model: Group-Based Role Assignment

### 2.1 Conceptual Design

```
┌─────────────────────────────────────────────────────────────┐
│               Proposed Permission Resolution                 │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│   User ──────► Groups (M:M) ──────► Group's Role           │
│                    │                      │                 │
│                    │                      ▼                 │
│                    │              Role Permissions          │
│                    │                      │                 │
│                    ▼                      ▼                 │
│            Group Overrides        ┌──────────┐             │
│            (optional)      ──────►│ MAXIMUM  │ = Effective │
│                                   │  ACCESS  │   Permissions│
│                                   └──────────┘             │
│                                                             │
└─────────────────────────────────────────────────────────────┘
```

### 2.2 Proposed Schema Changes

#### New: `groups.role_id` Column

```sql
ALTER TABLE groups ADD COLUMN role_id UUID REFERENCES roles(id) ON DELETE SET NULL;
CREATE INDEX idx_groups_role_id ON groups(role_id);
```

#### Optional: Keep `users.role_id` for Fallback

```sql
-- Retain for direct assignment edge cases (e.g., super_admin accounts)
-- OR deprecate and remove after migration
```

#### New: Permission Resolution Logic

```python
def get_effective_permissions(user: User) -> PermissionMatrix:
    if user.is_super_admin:
        return FULL_CONTRIBUTOR_ACCESS

    effective = {module: AccessLevel.NONE for module in Module}

    # 1. Apply fallback direct role (if retained)
    if user.role_id:
        for perm in get_role_permissions(user.role_id):
            effective[perm.module] = max(effective[perm.module], perm.access)

    # 2. Apply group roles (NEW)
    for group in user.groups:
        if group.role_id:
            for perm in get_role_permissions(group.role_id):
                effective[perm.module] = max(effective[perm.module], perm.access)

    # 3. Apply group-specific overrides
    for group in user.groups:
        for perm in group.permissions:
            effective[perm.module] = max(effective[perm.module], perm.access)

    return PermissionMatrix(**effective)
```

### 2.3 Model Comparison

| Aspect | Current Model | Proposed Model |
|--------|---------------|----------------|
| **User onboarding** | Assign role directly to user | Add user to group(s) |
| **Role changes** | Update each user's `role_id` | Update group's `role_id` (affects all members) |
| **IdP integration** | Map IdP groups to Catalyst groups, then manually assign roles | Map IdP groups to Catalyst groups, role inherited automatically |
| **Audit trail** | Track user role changes | Track group membership + group role changes |
| **Permission calculation** | Role + Group overrides | Group Role + Group overrides (+ optional fallback role) |

---

## 3. Identity Provider Best Practices

### 3.1 Common IdP Integration Patterns

| Pattern | Description | Catalyst Support |
|---------|-------------|------------------|
| **SCIM Provisioning** | Automated user/group sync via SCIM 2.0 API | Not yet implemented |
| **JIT Provisioning** | Create users on first SSO login | Supported (via JWT sync) |
| **Group Claims** | IdP sends group memberships in SAML/OIDC tokens | Can map to Catalyst groups |
| **Role Claims** | IdP sends role assignments in tokens | Requires custom claim mapping |

### 3.2 SCIM 2.0 Considerations

SCIM (System for Cross-domain Identity Management) is the standard for automated user lifecycle management:

```
┌──────────────┐     SCIM 2.0      ┌──────────────┐
│   Corporate  │ ──────────────►  │   Catalyst   │
│     IdP      │                  │   Platform   │
│  (Okta,      │  POST /Users     │              │
│   Azure AD,  │  PATCH /Users    │  /scim/v2/*  │
│   etc.)      │  POST /Groups    │              │
└──────────────┘  PATCH /Groups   └──────────────┘
```

**SCIM Group Operations:**
- `POST /Groups` - Create group with members
- `PATCH /Groups/{id}` - Add/remove members
- `GET /Groups` - List groups for reconciliation

**With Group-Based Roles:**
- IdP creates/syncs groups → Catalyst groups (with pre-assigned roles)
- IdP adds users to groups → Users inherit group roles automatically
- No per-user role configuration required

### 3.3 SAML/OIDC Group Claims

Most enterprise IdPs include group memberships in authentication tokens:

**SAML Assertion Example:**
```xml
<Attribute Name="groups">
  <AttributeValue>DataEngineers</AttributeValue>
  <AttributeValue>AnalyticsTeam</AttributeValue>
</Attribute>
```

**OIDC Token Claims:**
```json
{
  "sub": "user123",
  "groups": ["DataEngineers", "AnalyticsTeam"]
}
```

**Recommended Mapping Strategy:**
1. Configure IdP group-to-Catalyst group mapping (admin UI or config)
2. On authentication, sync group memberships from token
3. User permissions derived from group roles (no role sync needed)

### 3.4 Azure AD / Entra ID Specifics

| Feature | Recommendation |
|---------|----------------|
| **App Roles** | Define Catalyst roles as Azure AD App Roles, map to Catalyst groups |
| **Group Claims** | Enable group claims in token, filter to relevant groups |
| **Nested Groups** | Azure AD supports nested groups; flatten on sync |
| **Dynamic Groups** | Rules-based membership; syncs automatically via SCIM |

### 3.5 Okta Specifics

| Feature | Recommendation |
|---------|----------------|
| **SCIM Provisioning** | Native SCIM 2.0 support; recommended for enterprise |
| **Group Push** | Push Okta groups to Catalyst; enables automated sync |
| **Profile Mapping** | Map Okta profile attributes to Catalyst user fields |

---

## 4. Migration Strategy

### 4.1 Phase 1: Schema Extension (Non-Breaking)

```sql
-- Add role_id to groups (nullable, no immediate effect)
ALTER TABLE groups ADD COLUMN role_id UUID REFERENCES roles(id) ON DELETE SET NULL;

-- Add IdP metadata columns for future SCIM integration
ALTER TABLE groups ADD COLUMN idp_id VARCHAR(255);
ALTER TABLE groups ADD COLUMN idp_source VARCHAR(100);
ALTER TABLE users ADD COLUMN idp_id VARCHAR(255);
ALTER TABLE users ADD COLUMN idp_source VARCHAR(100);

-- Indexes
CREATE INDEX idx_groups_role_id ON groups(role_id);
CREATE INDEX idx_groups_idp_id ON groups(idp_id);
CREATE INDEX idx_users_idp_id ON users(idp_id);
```

### 4.2 Phase 2: Create Role-Bound Groups

For each existing role, create a corresponding group:

```sql
-- Create groups that mirror existing roles
INSERT INTO groups (id, name, description, role_id, created_at, updated_at)
SELECT
  gen_random_uuid(),
  r.name || ' Group',
  'Group for ' || r.name || ' role assignment',
  r.id,
  NOW(),
  NOW()
FROM roles r
WHERE NOT EXISTS (SELECT 1 FROM groups g WHERE g.name = r.name || ' Group');
```

### 4.3 Phase 3: Migrate User Assignments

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
  AND NOT EXISTS (
    SELECT 1 FROM user_groups ug
    WHERE ug.user_id = u.id AND ug.group_id = g.id
  );
```

### 4.4 Phase 4: Update Permission Resolution

Modify `core/permissions.py` to include group roles in calculation:

```python
def calculate_effective_permissions(
    user_role: Optional[Role],
    groups: List[GroupWithRole],
    is_super_admin: bool
) -> PermissionMatrix:
    if is_super_admin:
        return FULL_CONTRIBUTOR_ACCESS

    effective = {module: AccessLevel.NONE for module in Module}

    # Apply user's direct role (deprecated, for backward compatibility)
    if user_role:
        for perm in user_role.permissions:
            effective[perm.module] = max(effective[perm.module], perm.access)

    # Apply group roles (NEW - primary mechanism)
    for group in groups:
        if group.role:
            for perm in group.role.permissions:
                effective[perm.module] = max(effective[perm.module], perm.access)

    # Apply group-specific overrides
    for group in groups:
        for perm in group.permissions:
            effective[perm.module] = max(effective[perm.module], perm.access)

    return PermissionMatrix(**effective)
```

### 4.5 Phase 5: Deprecate Direct Role Assignment

1. **UI Changes**: Remove direct role assignment from User edit form
2. **API Changes**: Add deprecation warning to `PUT /users/{id}` when `role_id` is modified
3. **Documentation**: Update auth docs to recommend group-based assignment
4. **Feature Flag**: `ENABLE_DIRECT_ROLE_ASSIGNMENT` (default: true initially, then false)

### 4.6 Phase 6: SCIM Endpoint Implementation

```
/scim/v2/Users
/scim/v2/Groups
/scim/v2/ServiceProviderConfig
/scim/v2/Schemas
/scim/v2/ResourceTypes
```

---

## 5. UI/UX Implications

### 5.1 Group Management Changes

**Current Group Form:**
- Name, Description
- Members (user picker)
- Permissions (module access grid)

**Proposed Group Form:**
```
┌─────────────────────────────────────────────────────────┐
│ Edit Group: Data Engineers                              │
├─────────────────────────────────────────────────────────┤
│ Name: [Data Engineers                    ]              │
│ Description: [Production data engineering team    ]     │
│                                                         │
│ ┌─────────────────────────────────────────────────────┐ │
│ │ Role Assignment                                     │ │
│ │ ○ Inherit permissions from role:                   │ │
│ │   [▼ Data Engineer              ]                  │ │
│ │ ○ Custom permissions (no role)                     │ │
│ └─────────────────────────────────────────────────────┘ │
│                                                         │
│ ┌─────────────────────────────────────────────────────┐ │
│ │ Permission Overrides (optional)                    │ │
│ │ Add additional permissions beyond the role:        │ │
│ │                                                    │ │
│ │ Module          Access                             │ │
│ │ ─────────────── ──────────────────                │ │
│ │ [ ] BI          [▼ Contributor ]                   │ │
│ │ [ ] Scheduler   [▼ Reader      ]                   │ │
│ └─────────────────────────────────────────────────────┘ │
│                                                         │
│ Members: [+ Add Members]                                │
│ • alice@example.com                          [Remove]   │
│ • bob@example.com                            [Remove]   │
│                                                         │
│ IdP Sync: ⚠ Managed by Azure AD (read-only members)    │
│                                                         │
│ [Cancel]                              [Save Changes]    │
└─────────────────────────────────────────────────────────┘
```

### 5.2 User Management Changes

**User Permission View:**
```
┌─────────────────────────────────────────────────────────┐
│ User: alice@example.com                                 │
├─────────────────────────────────────────────────────────┤
│ Group Memberships:                                      │
│ ┌─────────────────────────────────────────────────────┐ │
│ │ Group             Role              Source          │ │
│ │ ───────────────── ───────────────── ─────────────  │ │
│ │ Data Engineers    Data Engineer     Azure AD        │ │
│ │ Analytics Team    Business Analyst  Manual          │ │
│ └─────────────────────────────────────────────────────┘ │
│                                                         │
│ Effective Permissions:                                  │
│ ┌─────────────────────────────────────────────────────┐ │
│ │ Module          Access      Source                  │ │
│ │ ─────────────── ─────────── ─────────────────────  │ │
│ │ Catalog         Contributor Data Engineers (role)   │ │
│ │ Ingestion       Contributor Data Engineers (role)   │ │
│ │ Query           Contributor Data Engineers (role)   │ │
│ │ BI              Contributor Analytics Team (role)   │ │
│ │ Logs            Reader      Data Engineers (role)   │ │
│ │ ...                                                 │ │
│ └─────────────────────────────────────────────────────┘ │
└─────────────────────────────────────────────────────────┘
```

---

## 6. Security Considerations

### 6.1 Privilege Escalation Prevention

| Risk | Mitigation |
|------|------------|
| User adds self to privileged group | Only `user_management:contributor` can modify group membership |
| IdP pushes elevated group membership | Audit log all IdP-originated changes; alerting on privileged group additions |
| Role change affects all group members | Require super_admin to modify role definitions |

### 6.2 Audit Requirements

New audit events for group-based roles:

```python
class AuditEventType(Enum):
    # Existing events...

    # New events for GBAC
    GROUP_ROLE_ASSIGNED = "group_role_assigned"      # Group linked to role
    GROUP_ROLE_REMOVED = "group_role_removed"        # Group unlinked from role
    USER_GROUP_SYNC = "user_group_sync"              # IdP membership sync
    GROUP_SYNC_FROM_IDP = "group_sync_from_idp"      # Group created/updated from IdP
```

### 6.3 IdP Trust Boundaries

```
┌────────────────────────────────────────────────────────────┐
│                    Trust Boundary                          │
│                                                            │
│  ┌──────────────┐          ┌──────────────┐               │
│  │   Corporate  │  SCIM/   │   Catalyst   │               │
│  │     IdP      │  OIDC    │   Platform   │               │
│  │              │ ◄─────── │              │               │
│  │  (Trusted)   │          │ (Validates)  │               │
│  └──────────────┘          └──────────────┘               │
│                                                            │
│  - Catalyst trusts IdP for user identity                  │
│  - Catalyst trusts IdP for group membership               │
│  - Catalyst DOES NOT trust IdP for role definitions       │
│  - Roles are managed exclusively within Catalyst          │
│  - Group-to-role mapping is managed within Catalyst       │
│                                                            │
└────────────────────────────────────────────────────────────┘
```

---

## 7. Implementation Recommendations

### 7.1 Short-Term (1-2 Sprints)

1. **Add `role_id` to groups table** - Non-breaking schema change
2. **Update permission calculation** - Include group roles
3. **Update Group API** - Support role assignment on group create/update
4. **Update Group UI** - Add role selector to group form
5. **Create default role-bound groups** - Mirror existing roles

### 7.2 Medium-Term (3-4 Sprints)

1. **Migrate existing users** - Add to role-bound groups based on current role
2. **Add IdP metadata columns** - Prepare for SCIM integration
3. **Deprecate direct role assignment** - Add warnings, feature flag
4. **Update documentation** - Reflect group-based model

### 7.3 Long-Term (Future Releases)

1. **SCIM 2.0 endpoints** - `/scim/v2/Users`, `/scim/v2/Groups`
2. **IdP configuration UI** - SAML/OIDC settings, group mapping
3. **Automated group sync** - Reconcile IdP groups periodically
4. **Remove direct role assignment** - After migration complete

---

## 8. Alternative Approaches Considered

### 8.1 Pure RBAC (Role-Based Access Control)

**Approach:** Users have roles, roles have permissions. No groups.

**Pros:**
- Simple model
- Direct role assignment

**Cons:**
- Doesn't scale with IdP integration
- No team-based management
- Every user needs individual role assignment

**Verdict:** ❌ Not recommended for enterprise use

### 8.2 Pure ABAC (Attribute-Based Access Control)

**Approach:** Permissions based on user/resource attributes, evaluated at runtime.

**Pros:**
- Very flexible
- Context-aware decisions

**Cons:**
- Complex policy language
- Performance overhead
- Harder to audit

**Verdict:** ❌ Over-engineered for current needs

### 8.3 Hybrid GBAC (Recommended)

**Approach:** Groups with assigned roles + optional overrides. Users inherit roles via groups.

**Pros:**
- IdP-compatible (group claims map directly)
- Team-based management
- Role reuse across groups
- Optional fine-tuning via overrides

**Cons:**
- Slightly more complex than pure RBAC
- Migration required

**Verdict:** ✅ Best balance of scalability and simplicity

---

## 9. Success Metrics

| Metric | Current | Target |
|--------|---------|--------|
| Time to onboard new user | Manual role assignment | Automatic via group membership |
| IdP integration complexity | Custom per-user sync | Standard group claim mapping |
| Permission audit clarity | Multiple sources (role + groups) | Clear group-role inheritance |
| Bulk permission changes | Update each user | Update group role (single change) |

---

## 10. Conclusion

The proposed Group-Based Role Assignment model is strongly recommended for the following reasons:

1. **IdP Compatibility**: Enterprise IdPs (Azure AD, Okta, etc.) natively support group membership sync via SCIM and OIDC/SAML group claims. Mapping these to Catalyst groups with assigned roles creates a seamless integration path.

2. **Operational Efficiency**: Managing permissions through groups rather than individual users reduces administrative overhead and human error.

3. **Scalability**: As the user base grows, group-based management scales linearly while individual role assignment scales quadratically.

4. **Industry Standard**: GBAC is the de facto standard in enterprise identity management (AWS IAM Groups, Azure AD Groups, etc.).

5. **Backward Compatible**: The migration can be done incrementally without breaking existing functionality.

The recommended implementation preserves the existing permission model while adding the group-role relationship, ensuring a smooth transition for current users while enabling enterprise IdP integration.

---

## Appendix A: Database Schema Diff

```sql
-- Phase 1: Add role_id to groups
ALTER TABLE groups ADD COLUMN role_id UUID REFERENCES roles(id) ON DELETE SET NULL;
ALTER TABLE groups ADD COLUMN idp_id VARCHAR(255);
ALTER TABLE groups ADD COLUMN idp_source VARCHAR(100);
ALTER TABLE groups ADD COLUMN is_idp_managed BOOLEAN DEFAULT FALSE;

ALTER TABLE users ADD COLUMN idp_id VARCHAR(255);
ALTER TABLE users ADD COLUMN idp_source VARCHAR(100);

CREATE INDEX idx_groups_role_id ON groups(role_id);
CREATE INDEX idx_groups_idp_id ON groups(idp_id);
CREATE INDEX idx_users_idp_id ON users(idp_id);

-- Phase 2: New audit event types
ALTER TYPE audit_event_type ADD VALUE 'group_role_assigned';
ALTER TYPE audit_event_type ADD VALUE 'group_role_removed';
ALTER TYPE audit_event_type ADD VALUE 'user_group_sync';
ALTER TYPE audit_event_type ADD VALUE 'group_sync_from_idp';
```

## Appendix B: API Changes

### Groups Endpoint Updates

```
POST /groups
{
  "name": "Data Engineers",
  "description": "Production data engineering team",
  "role_id": "a0000001-0000-0000-0000-000000000001",  // NEW
  "permissions": [...],  // Optional overrides
  "user_ids": [...]
}

PUT /groups/{group_id}
{
  "role_id": "a0000001-0000-0000-0000-000000000001",  // NEW
  ...
}

GET /groups/{group_id}
Response includes:
{
  "id": "...",
  "name": "Data Engineers",
  "role": {  // NEW: populated role object
    "id": "a0000001-0000-0000-0000-000000000001",
    "name": "Data Engineer",
    "permissions": [...]
  },
  "permissions": [...],  // Group-specific overrides
  "members": [...]
}
```

### New SCIM Endpoints (Future)

```
GET    /scim/v2/Users
POST   /scim/v2/Users
GET    /scim/v2/Users/{id}
PUT    /scim/v2/Users/{id}
PATCH  /scim/v2/Users/{id}
DELETE /scim/v2/Users/{id}

GET    /scim/v2/Groups
POST   /scim/v2/Groups
GET    /scim/v2/Groups/{id}
PUT    /scim/v2/Groups/{id}
PATCH  /scim/v2/Groups/{id}
DELETE /scim/v2/Groups/{id}

GET    /scim/v2/ServiceProviderConfig
GET    /scim/v2/Schemas
GET    /scim/v2/ResourceTypes
```

## Appendix C: Default Groups Configuration

The following groups should be created during platform setup. Each group is assigned a role that defines baseline permissions, with optional overrides for specific use cases.

### C.1 Core Role-Based Groups

These groups directly map to the existing seed roles and serve as the primary permission assignment mechanism.

| Group ID | Group Name | Assigned Role | Description | Use Case |
|----------|------------|---------------|-------------|----------|
| `b0000001-0000-0000-0000-000000000001` | **Platform Administrators** | *(super_admin flag)* | Full platform access, user management | IT admins, platform owners |
| `b0000001-0000-0000-0000-000000000002` | **Data Engineers** | Data Engineer | Build and maintain data pipelines | ETL developers, data platform team |
| `b0000001-0000-0000-0000-000000000003` | **Business Analysts** | Business Analyst | Create dashboards and run queries | BI team, report builders |
| `b0000001-0000-0000-0000-000000000004` | **Data Scientists** | Data Scientist | Data exploration and transformation | ML engineers, analysts |
| `b0000001-0000-0000-0000-000000000005` | **Viewers** | Viewer | Read-only access to catalog and BI | Stakeholders, executives |

### C.2 Permission Matrix by Group

#### Platform Administrators
| Module | Access | Notes |
|--------|--------|-------|
| All modules | Contributor | Via `is_super_admin` flag on group members |

#### Data Engineers Group (Role: Data Engineer)
| Module | Access | Source |
|--------|--------|--------|
| catalog | Contributor | Role |
| ingestion | Contributor | Role |
| wrangling | Contributor | Role |
| query | Contributor | Role |
| bi | Contributor | Role |
| logs | Reader | Role |
| scheduler | Contributor | Role |
| configurations | Contributor | Role |
| user_management | None | Role |

#### Business Analysts Group (Role: Business Analyst)
| Module | Access | Source |
|--------|--------|--------|
| catalog | Reader | Role |
| ingestion | None | Role |
| wrangling | None | Role |
| query | Reader | Role |
| bi | Contributor | Role |
| logs | None | Role |
| scheduler | None | Role |
| configurations | None | Role |
| user_management | None | Role |

#### Data Scientists Group (Role: Data Scientist)
| Module | Access | Source |
|--------|--------|--------|
| catalog | Reader | Role |
| ingestion | Contributor | Role |
| wrangling | Contributor | Role |
| query | Contributor | Role |
| bi | Reader | Role |
| logs | None | Role |
| scheduler | None | Role |
| configurations | None | Role |
| user_management | None | Role |

#### Viewers Group (Role: Viewer) - DEFAULT
| Module | Access | Source |
|--------|--------|--------|
| catalog | Reader | Role |
| ingestion | None | Role |
| wrangling | None | Role |
| query | Reader | Role |
| bi | Reader | Role |
| logs | None | Role |
| scheduler | None | Role |
| configurations | None | Role |
| user_management | None | Role |

### C.3 Extended Groups (Optional)

These groups provide specialized access patterns for common enterprise scenarios.

| Group ID | Group Name | Assigned Role | Overrides | Use Case |
|----------|------------|---------------|-----------|----------|
| `b0000001-0000-0000-0000-000000000010` | **Scheduler Operators** | Viewer | +scheduler:contributor | Operations team managing scheduled jobs |
| `b0000001-0000-0000-0000-000000000011` | **Log Auditors** | Viewer | +logs:reader | Compliance and audit team |
| `b0000001-0000-0000-0000-000000000012` | **Config Managers** | Viewer | +configurations:contributor | Platform configuration team |
| `b0000001-0000-0000-0000-000000000013` | **Ingestion Operators** | Viewer | +ingestion:contributor, +catalog:reader | Data loading team (no transformation) |
| `b0000001-0000-0000-0000-000000000014` | **Query Power Users** | Business Analyst | +wrangling:reader | Analysts who need to view transformations |

### C.4 SQL Seed Script

```sql
-- Default Groups with Role Assignments
-- Run after roles are seeded

INSERT INTO groups (id, name, description, role_id, created_at, updated_at) VALUES
-- Core role-based groups
('b0000001-0000-0000-0000-000000000001', 'Platform Administrators',
 'Full platform access including user management. Members should have is_super_admin=true.',
 NULL, NOW(), NOW()),

('b0000001-0000-0000-0000-000000000002', 'Data Engineers',
 'Build and maintain data pipelines, manage catalog and ingestion.',
 'a0000001-0000-0000-0000-000000000001', NOW(), NOW()),  -- Data Engineer role

('b0000001-0000-0000-0000-000000000003', 'Business Analysts',
 'Create dashboards, run queries, and explore data.',
 'a0000001-0000-0000-0000-000000000002', NOW(), NOW()),  -- Business Analyst role

('b0000001-0000-0000-0000-000000000004', 'Data Scientists',
 'Data exploration, transformation, and analysis.',
 'a0000001-0000-0000-0000-000000000003', NOW(), NOW()),  -- Data Scientist role

('b0000001-0000-0000-0000-000000000005', 'Viewers',
 'Read-only access to catalog, queries, and dashboards. Default group for new users.',
 'a0000001-0000-0000-0000-000000000004', NOW(), NOW()),  -- Viewer role

-- Extended specialized groups
('b0000001-0000-0000-0000-000000000010', 'Scheduler Operators',
 'Operations team managing scheduled jobs.',
 'a0000001-0000-0000-0000-000000000004', NOW(), NOW()),  -- Viewer role + override

('b0000001-0000-0000-0000-000000000011', 'Log Auditors',
 'Compliance and audit team with log access.',
 'a0000001-0000-0000-0000-000000000004', NOW(), NOW()),  -- Viewer role + override

('b0000001-0000-0000-0000-000000000012', 'Config Managers',
 'Platform configuration management team.',
 'a0000001-0000-0000-0000-000000000004', NOW(), NOW()),  -- Viewer role + override

('b0000001-0000-0000-0000-000000000013', 'Ingestion Operators',
 'Data loading team for batch ingestion operations.',
 'a0000001-0000-0000-0000-000000000004', NOW(), NOW()),  -- Viewer role + override

('b0000001-0000-0000-0000-000000000014', 'Query Power Users',
 'Analysts who need additional wrangling visibility.',
 'a0000001-0000-0000-0000-000000000002', NOW(), NOW());  -- Business Analyst role + override

-- Group permission overrides for extended groups
INSERT INTO group_permissions (group_id, module, access, created_at, updated_at) VALUES
-- Scheduler Operators: +scheduler:contributor
('b0000001-0000-0000-0000-000000000010', 'scheduler', 'contributor', NOW(), NOW()),

-- Log Auditors: +logs:reader
('b0000001-0000-0000-0000-000000000011', 'logs', 'reader', NOW(), NOW()),

-- Config Managers: +configurations:contributor
('b0000001-0000-0000-0000-000000000012', 'configurations', 'contributor', NOW(), NOW()),

-- Ingestion Operators: +ingestion:contributor, +catalog:reader
('b0000001-0000-0000-0000-000000000013', 'ingestion', 'contributor', NOW(), NOW()),
('b0000001-0000-0000-0000-000000000013', 'catalog', 'reader', NOW(), NOW()),

-- Query Power Users: +wrangling:reader
('b0000001-0000-0000-0000-000000000014', 'wrangling', 'reader', NOW(), NOW());
```

### C.5 IdP Group Mapping Recommendations

When integrating with corporate IdPs, map external groups to Catalyst groups:

| IdP Group Pattern | Catalyst Group | Notes |
|-------------------|----------------|-------|
| `Catalyst-Admins` or `Platform-Admins` | Platform Administrators | Requires manual super_admin flag |
| `Data-Engineering` or `DE-Team` | Data Engineers | Full data pipeline access |
| `BI-Team` or `Analytics` | Business Analysts | Dashboard and query access |
| `Data-Science` or `ML-Team` | Data Scientists | Exploration and transformation |
| `Catalyst-Users` or `All-Employees` | Viewers | Default read-only access |

**IdP Mapping Configuration (Future):**
```json
{
  "idp_group_mappings": [
    {
      "idp_pattern": "^Catalyst-Admins$",
      "catalyst_group_id": "b0000001-0000-0000-0000-000000000001",
      "set_super_admin": true
    },
    {
      "idp_pattern": "^Data-Engineering.*$",
      "catalyst_group_id": "b0000001-0000-0000-0000-000000000002"
    },
    {
      "idp_pattern": "^(BI-Team|Analytics)$",
      "catalyst_group_id": "b0000001-0000-0000-0000-000000000003"
    },
    {
      "idp_pattern": "^(Data-Science|ML-.*)$",
      "catalyst_group_id": "b0000001-0000-0000-0000-000000000004"
    },
    {
      "idp_pattern": ".*",
      "catalyst_group_id": "b0000001-0000-0000-0000-000000000005",
      "fallback": true
    }
  ]
}
```

### C.6 New User Default Group Assignment

When a new user is provisioned (via SCIM, JIT, or manual creation):

1. **With IdP Integration**: User is added to Catalyst groups based on IdP group claims
2. **Without IdP Integration**: User is added to the **Viewers** group by default
3. **First User**: First user registered becomes super_admin AND member of Platform Administrators

```python
async def assign_default_groups(user_id: UUID, idp_groups: Optional[List[str]] = None):
    if idp_groups:
        # Map IdP groups to Catalyst groups
        catalyst_groups = await map_idp_groups(idp_groups)
        for group_id in catalyst_groups:
            await add_user_to_group(user_id, group_id)
    else:
        # Default to Viewers group
        await add_user_to_group(user_id, VIEWERS_GROUP_ID)
```
