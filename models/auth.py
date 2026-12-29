"""Authentication and RBAC models for Catalyst AI Datalake."""

from datetime import datetime
from enum import Enum
from typing import Annotated, Any, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, RootModel


# ============================================================================
# Module Keys
# ============================================================================

# Modules are dynamic — the set of valid keys lives in the module registry
# (core/module_registry.py, backed by public.modules). Models validate only
# the key *shape*; registry membership is checked at API boundaries.
MODULE_KEY_PATTERN = r"^[a-z][a-z0-9_]{1,63}$"

# Type alias for readability in signatures. Use plain string literals for
# module keys (e.g. "catalog"); the registry is the source of truth.
Module = str

ModuleKey = Annotated[str, Field(pattern=MODULE_KEY_PATTERN)]


# ============================================================================
# Enums
# ============================================================================


class AccessLevel(str, Enum):
    """Access levels for permissions.

    Each level is a named bundle of a module's declared actions (ADR 0001):
    reader = {read}, contributor = {read, write, ...}, admin = all actions
    including manage. Ordered none < reader < contributor < admin, matching
    the SQL access_level enum order. ``admin`` is a per-module grant and is
    unrelated to ``is_super_admin`` (a user-wide bypass).
    """

    NONE = "none"
    READER = "reader"
    CONTRIBUTOR = "contributor"
    ADMIN = "admin"

    @property
    def rank(self) -> int:
        """Position in the level order (none=0 ... admin=3)."""
        return _ACCESS_LEVEL_RANK[self]

    def __ge__(self, other: "AccessLevel") -> bool:
        """Compare access levels: admin >= contributor >= reader >= none."""
        return _ACCESS_LEVEL_RANK[self] >= _ACCESS_LEVEL_RANK[other]

    def __gt__(self, other: "AccessLevel") -> bool:
        return _ACCESS_LEVEL_RANK[self] > _ACCESS_LEVEL_RANK[other]

    def __le__(self, other: "AccessLevel") -> bool:
        return other >= self

    def __lt__(self, other: "AccessLevel") -> bool:
        return other > self


# Declaration order is the rank order; must match the SQL access_level enum
# (docker/supabase/init/23-access-level-admin.sql appends 'admin' last).
_ACCESS_LEVEL_RANK: dict[AccessLevel, int] = {
    level: rank for rank, level in enumerate(AccessLevel)
}


class AuditEventType(str, Enum):
    """Types of authentication-related events for audit logging."""

    LOGIN_SUCCESS = "login_success"
    LOGIN_FAILURE = "login_failure"
    LOGOUT = "logout"
    TOKEN_REFRESH = "token_refresh"
    PERMISSION_DENIED = "permission_denied"
    PASSWORD_CHANGE = "password_change"
    USER_CREATED = "user_created"
    USER_UPDATED = "user_updated"
    USER_DELETED = "user_deleted"
    ROLE_CREATED = "role_created"
    ROLE_UPDATED = "role_updated"
    ROLE_DELETED = "role_deleted"
    GROUP_CREATED = "group_created"
    GROUP_UPDATED = "group_updated"
    GROUP_DELETED = "group_deleted"
    API_KEY_CREATED = "api_key_created"
    API_KEY_ROTATED = "api_key_rotated"
    API_KEY_REVOKED = "api_key_revoked"
    PERMISSION_CHANGED = "permission_changed"
    # Personal API key events
    PERSONAL_KEY_CREATED = "personal_key_created"
    PERSONAL_KEY_ROTATED = "personal_key_rotated"
    PERSONAL_KEY_REVOKED = "personal_key_revoked"
    PERSONAL_KEY_EXPIRED = "personal_key_expired"
    PERSONAL_KEYS_REVOKED_PASSWORD_CHANGE = "personal_keys_revoked_password_change"
    # GBAC events
    GROUP_ROLE_ASSIGNED = "group_role_assigned"
    GROUP_ROLE_REMOVED = "group_role_removed"
    USER_GROUP_SYNC = "user_group_sync"
    GROUP_SYNC_FROM_IDP = "group_sync_from_idp"
    # Entra SSO (add_entra_sso.sql; details carry ids and codes only)
    SSO_PROVIDER_CHANGED = "sso_provider_changed"
    SSO_MAPPING_CHANGED = "sso_mapping_changed"
    SSO_LINK_CHANGED = "sso_link_changed"
    SSO_MEMBERSHIP_CHANGED = "sso_membership_changed"
    SSO_SESSION_REVOKED = "sso_session_revoked"
    # Sign-in for the MCP servers (add_mcp_sign_in.sql; ids and codes only)
    OAUTH_CLIENT_REGISTERED = "oauth_client_registered"
    OAUTH_CLIENT_CHANGED = "oauth_client_changed"
    OAUTH_RESOURCE_CHANGED = "oauth_resource_changed"
    OAUTH_CONSENT_GRANTED = "oauth_consent_granted"
    OAUTH_CONSENT_DENIED = "oauth_consent_denied"
    OAUTH_TOKEN_ISSUED = "oauth_token_issued"
    OAUTH_TOKEN_REFRESHED = "oauth_token_refreshed"
    OAUTH_ACCESS_REVOKED = "oauth_access_revoked"
    OAUTH_REQUEST_REFUSED = "oauth_request_refused"
    # Service directory (add_service_directory.sql; never the search text)
    DIRECTORY_PERSON_READ = "directory_person_read"
    DIRECTORY_SEARCH = "directory_search"


# ============================================================================
# Personal API Key Constants
# ============================================================================

MAX_PERSONAL_KEYS_PER_USER = 20
PERSONAL_KEY_MAX_EXPIRATION_DAYS = 365
# Presets offered by the UI; the API accepts any 1..MAX value, or null for never.
PERSONAL_KEY_EXPIRATION_PRESETS_DAYS = (1, 7, 14, 30, 180, 365)
PERSONAL_KEY_DEFAULT_EXPIRATION_DAYS = 7


# ============================================================================
# Password Policy Constants
# ============================================================================

# NIST-style policy: enforce length, not composition rules. Applies only when
# a NEW password is set — existing users keep working until their next change.
PASSWORD_MIN_LENGTH = 12


# ============================================================================
# Permission Models
# ============================================================================


class Permission(BaseModel):
    """A single module permission."""

    module: ModuleKey
    access: AccessLevel


class PermissionMatrix(RootModel[dict[str, AccessLevel]]):
    """Effective access levels keyed by module.

    Serializes to a plain JSON object ({"catalog": "reader", ...}), the same
    wire shape as the previous fixed-field model. Modules absent from the
    dict resolve to NONE, so consumers never need the full module list.
    """

    root: dict[str, AccessLevel] = Field(default_factory=dict)

    def get(self, module: Module) -> AccessLevel:
        """Get access level for a module (NONE if absent)."""
        return self.root.get(module, AccessLevel.NONE)

    def has_access(self, module: Module, required: AccessLevel) -> bool:
        """Check if permission matrix grants required access to module."""
        return self.get(module) >= required

    def modules(self) -> list[Module]:
        """Module keys present in the matrix."""
        return list(self.root.keys())


# ============================================================================
# Role Models
# ============================================================================


class RoleBase(BaseModel):
    """Base role model with common fields."""

    name: str = Field(..., min_length=2, max_length=100)
    description: Optional[str] = None


class RoleCreate(RoleBase):
    """Request model for creating a role."""

    is_default: bool = False
    permissions: list[Permission] = []


class RoleUpdate(BaseModel):
    """Request model for updating a role."""

    name: Optional[str] = Field(None, min_length=2, max_length=100)
    description: Optional[str] = None
    is_default: Optional[bool] = None
    permissions: Optional[list[Permission]] = None


class Role(RoleBase):
    """Role response model."""

    id: UUID
    is_default: bool
    permissions: list[Permission] = []
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# ============================================================================
# User Models
# ============================================================================


class UserBase(BaseModel):
    """Base user model with common fields."""

    email: EmailStr
    display_name: Optional[str] = None


class UserCreate(UserBase):
    """Request model for creating a user."""

    role_id: Optional[UUID] = None
    is_super_admin: bool = False
    group_ids: list[UUID] = []


class UserUpdate(BaseModel):
    """Request model for updating a user."""

    email: Optional[EmailStr] = None
    display_name: Optional[str] = None
    role_id: Optional[UUID] = None
    is_active: Optional[bool] = None
    is_super_admin: Optional[bool] = None
    group_ids: Optional[list[UUID]] = None


class SetPasswordRequest(BaseModel):
    """Admin password reset request."""

    password: str = Field(
        ...,
        min_length=PASSWORD_MIN_LENGTH,
        description=f"New password (min {PASSWORD_MIN_LENGTH} chars)",
    )


class ChangePasswordRequest(BaseModel):
    """Self-service password change request.

    current_password is deliberately not length-checked so users with
    legacy shorter passwords can still change to a compliant one.
    """

    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=PASSWORD_MIN_LENGTH)


class UserSummary(UserBase):
    """Minimal user representation for listings."""

    email: str  # Override EmailStr - response model must accept internal emails like anonymous@catalyst.local
    id: UUID
    is_active: bool
    is_super_admin: bool
    role_name: Optional[str] = None
    group_names: list[str] = []
    is_idp_managed: bool = False  # SSO-only account (Entra JIT), no local password
    setup_super_admin: bool = False  # permanent local break-glass account
    # User listings: display names of linked SSO providers, and of providers with
    # an open, unexpired admin-expected link (Entra SSO).
    sso_providers: list[str] = []
    sso_link_pending: list[str] = []
    # Group member listings: set when an SSO mapping manages this membership.
    added_via: Optional[str] = None
    managed_by_provider: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class User(UserBase):
    """Full user response model."""

    email: str  # Override EmailStr - response model must accept internal emails like anonymous@catalyst.local
    id: UUID
    supabase_id: Optional[UUID] = None
    role_id: Optional[UUID] = None
    role: Optional[Role] = None
    is_active: bool
    is_super_admin: bool
    last_login_at: Optional[datetime] = None
    is_idp_managed: bool = False
    setup_super_admin: bool = False
    groups: list["GroupSummary"] = []
    effective_permissions: PermissionMatrix = Field(default_factory=PermissionMatrix)
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# ============================================================================
# Group Models
# ============================================================================


class GroupBase(BaseModel):
    """Base group model with common fields."""

    name: str = Field(..., min_length=2, max_length=100)
    description: Optional[str] = None


class GroupCreate(GroupBase):
    """Request model for creating a group."""

    role_id: Optional[UUID] = None  # Assign a role to this group
    permissions: list[Permission] = []  # Override permissions
    user_ids: list[UUID] = []


class GroupUpdate(BaseModel):
    """Request model for updating a group."""

    name: Optional[str] = Field(None, min_length=2, max_length=100)
    description: Optional[str] = None
    role_id: Optional[UUID] = None  # Can be explicitly set to None to remove
    permissions: Optional[list[Permission]] = None
    user_ids: Optional[list[UUID]] = None


class GroupSummary(GroupBase):
    """Minimal group representation."""

    id: UUID
    role_id: Optional[UUID] = None
    role_name: Optional[str] = None
    member_count: int = 0
    # A user's group listing: set when an SSO mapping manages this membership.
    added_via: Optional[str] = None
    managed_by_provider: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class Group(GroupBase):
    """Full group response model."""

    id: UUID
    role_id: Optional[UUID] = None
    role: Optional["Role"] = None  # Full role object when loaded
    permissions: list[Permission] = []  # Override permissions
    members: list[UserSummary] = []
    is_idp_managed: bool = False
    idp_source: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# ============================================================================
# Service Account Models
# ============================================================================


class ServiceAccountBase(BaseModel):
    """Base service account model with common fields."""

    name: str = Field(..., min_length=2, max_length=100)
    description: Optional[str] = None


class ServiceAccountCreate(ServiceAccountBase):
    """Request model for creating a service account."""

    role_id: Optional[UUID] = None
    permissions: list[Permission] = []
    expires_at: Optional[datetime] = None


class ServiceAccountUpdate(BaseModel):
    """Request model for updating a service account."""

    name: Optional[str] = Field(None, min_length=2, max_length=100)
    description: Optional[str] = None
    role_id: Optional[UUID] = None
    permissions: Optional[list[Permission]] = None
    is_active: Optional[bool] = None
    expires_at: Optional[datetime] = None


class ServiceAccount(ServiceAccountBase):
    """Service account response model (without key)."""

    id: UUID
    key_prefix: str
    role_id: Optional[UUID] = None
    permissions: list[Permission] = []
    is_active: bool
    last_used_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    created_by: Optional[UUID] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class ServiceAccountWithKey(ServiceAccount):
    """Service account with the API key (only returned on creation)."""

    api_key: str  # Full API key, only shown once


# ============================================================================
# Auth Response Models
# ============================================================================


class AuthStatus(BaseModel):
    """Auth status response."""

    enabled: bool
    supabase_url: Optional[str] = None


class TokenResponse(BaseModel):
    """Token response from Supabase (for reference)."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    refresh_token: str
    user: dict[str, Any]


class CurrentUser(BaseModel):
    """Current authenticated user with permissions.

    Frozen: a resolved CurrentUser is shared by reference across concurrent
    requests bearing the same credential (the auth middleware caches it), so it
    must never be mutated in place — that would poison every other request's
    identity. Immutability makes that a load-time error instead of a silent
    cross-request privilege bug.
    """

    model_config = ConfigDict(frozen=True)

    id: UUID
    supabase_id: Optional[UUID] = None
    email: str
    display_name: Optional[str] = None
    role: Optional[Role] = None
    groups: list[GroupSummary] = []
    is_super_admin: bool
    effective_permissions: PermissionMatrix
    is_service_account: bool = False


# ============================================================================
# Audit Log Models
# ============================================================================


class AuthAuditLogItem(BaseModel):
    """Auth audit log entry."""

    id: int
    event_type: AuditEventType
    user_id: Optional[UUID] = None
    service_account_id: Optional[UUID] = None
    ip_address: Optional[str] = None
    user_agent: Optional[str] = None
    details: Optional[dict[str, Any]] = None
    created_at: datetime

    class Config:
        from_attributes = True


class AuthAuditLogResponse(BaseModel):
    """Paginated auth audit log response."""

    items: list[AuthAuditLogItem]
    total: int
    limit: int
    offset: int


# ============================================================================
# List Response Models
# ============================================================================


class UserListResponse(BaseModel):
    """Paginated user list response."""

    users: list[UserSummary]
    total: int
    limit: int
    offset: int


class RoleListResponse(BaseModel):
    """Role list response."""

    roles: list[Role]
    total: int


class GroupListResponse(BaseModel):
    """Group list response."""

    groups: list[GroupSummary]
    total: int


class ServiceAccountListResponse(BaseModel):
    """Service account list response."""

    accounts: list[ServiceAccount]
    total: int


# ============================================================================
# Personal API Key Models
# ============================================================================


class UserApiKeyBase(BaseModel):
    """Base personal API key model."""

    name: str = Field(
        ...,
        min_length=2,
        max_length=100,
        pattern=r"^[a-zA-Z0-9][a-zA-Z0-9\s_-]*$",
        description="Key name (alphanumeric, spaces, underscores, hyphens)",
    )
    description: Optional[str] = None


class UserApiKeyCreate(UserApiKeyBase):
    """Request model for creating a personal API key."""

    expires_in_days: Optional[int] = Field(
        default=PERSONAL_KEY_DEFAULT_EXPIRATION_DAYS,
        ge=1,
        le=PERSONAL_KEY_MAX_EXPIRATION_DAYS,
        description=(
            f"Days until expiration (1-{PERSONAL_KEY_MAX_EXPIRATION_DAYS}); "
            "null means the key never expires"
        ),
    )


class UserApiKey(UserApiKeyBase):
    """Personal API key response model (without the key itself)."""

    id: UUID
    user_id: UUID
    key_prefix: str
    is_active: bool
    last_used_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None  # None = never expires
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class UserApiKeyWithKey(UserApiKey):
    """Personal API key with the actual key (only returned on creation/rotation)."""

    api_key: str  # Full API key, only shown once


class UserApiKeyListResponse(BaseModel):
    """Personal API key list response."""

    keys: list[UserApiKey]
    total: int
    max_allowed: int = MAX_PERSONAL_KEYS_PER_USER


# Forward reference updates
User.model_rebuild()
Group.model_rebuild()
