"""Pydantic models for endpoint security configuration."""

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class AuthMode(str, Enum):
    """Authentication mode for API endpoints."""

    NO_AUTH = "no_auth"
    KEY_AUTH = "key_auth"


# Modules that cannot be set to no_auth (security-critical)
PROTECTED_MODULES: set[str] = {"configurations", "user_management"}

# All available modules
ALL_MODULES: list[str] = [
    "catalog",
    "ingestion",
    "wrangling",
    "query",
    "bi",
    "logs",
    "scheduler",
    "configurations",
    "user_management",
    "functions",
    "gists",
]


class EndpointPolicy(BaseModel):
    """Response model for an endpoint policy."""

    id: int
    module: str
    auth_mode: AuthMode
    description: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    updated_by: str

    class Config:
        from_attributes = True


class EndpointPolicyUpdate(BaseModel):
    """Request model for updating an endpoint policy."""

    auth_mode: AuthMode = Field(..., description="Authentication mode for the module")
    reason: Optional[str] = Field(None, description="Reason for the change")


class EndpointPolicyAudit(BaseModel):
    """Response model for a policy audit entry."""

    id: int
    module: str
    old_auth_mode: Optional[AuthMode] = None
    new_auth_mode: AuthMode
    changed_by: str
    changed_at: datetime
    ip_address: Optional[str] = None
    reason: Optional[str] = None

    class Config:
        from_attributes = True


class EndpointPolicySummary(BaseModel):
    """Summary of an endpoint policy for listing."""

    module: str
    auth_mode: AuthMode
    description: Optional[str] = None
    updated_at: datetime
    updated_by: str
    is_protected: bool = False


class EndpointPolicyListResponse(BaseModel):
    """Response model for listing all endpoint policies."""

    policies: list[EndpointPolicySummary]
    total: int


class BulkPolicyUpdate(BaseModel):
    """Request model for bulk updating endpoint policies."""

    updates: list[tuple[str, AuthMode]] = Field(
        ..., description="List of (module, auth_mode) tuples to update"
    )
    reason: Optional[str] = Field(None, description="Reason for the changes")


class BulkUpdateResponse(BaseModel):
    """Response model for bulk update operation."""

    success: bool
    updated_count: int
    skipped_modules: list[str] = Field(
        default_factory=list, description="Modules that were skipped (e.g., protected)"
    )
    message: str


class EndpointPolicyAuditListResponse(BaseModel):
    """Response model for listing audit entries."""

    items: list[EndpointPolicyAudit]
    total: int
    limit: int
    offset: int
