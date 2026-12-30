"""Models of the headless agent path (spec fc2ee8af §3). The conversational
agents were removed by CAT-388; Reactions and this path go with CAT-401.

Every row is tenant-scoped: a Foundry Workspace (``workspace_ref``, the org
slug) plus exactly one principal (user or service account). ``Scope`` is what
the repository requires on every read and stamps on every write, so a query
can never be written without tenancy.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

WORKSPACE_REF_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,511}$"


class Principal(BaseModel):
    """Exactly one of ``user_id`` / ``service_account_id``."""
    model_config = {"frozen": True}
    user_id: Optional[UUID] = None
    service_account_id: Optional[UUID] = None

    @model_validator(mode="after")
    def _exactly_one(self) -> "Principal":
        if (self.user_id is None) == (self.service_account_id is None):
            raise ValueError("a principal is exactly one of user_id or service_account_id")
        return self

    @property
    def id(self) -> UUID:
        return self.user_id if self.user_id is not None else self.service_account_id  # type: ignore[return-value]

    @property
    def is_user(self) -> bool:
        return self.user_id is not None


class Scope(BaseModel):
    """Tenancy for one request: the Workspace and the acting principal."""
    model_config = {"frozen": True}
    workspace_ref: str = Field(..., pattern=WORKSPACE_REF_PATTERN)
    principal: Principal


class DefinitionScope(str, Enum):
    PERSONAL = "personal"
    WORKSPACE = "workspace"
    GALLERY = "gallery"


class RuleScope(str, Enum):
    PLATFORM = "platform"
    WORKSPACE = "workspace"
    USER = "user"


class RuleEffect(str, Enum):
    DENY = "deny"
    ASK = "ask"
    ALLOW = "allow"


class _Row(BaseModel):
    model_config = {"frozen": True, "extra": "ignore"}


class AgentDefinition(_Row):
    id: UUID
    scope: DefinitionScope
    owner_ref: Optional[str]
    workspace_ref: Optional[str]
    user_id: Optional[UUID]
    service_account_id: Optional[UUID]
    slug: str
    version: int
    frontmatter: dict[str, Any]
    system_prompt: str
    source: str
    created_by: Optional[UUID]
    created_at: datetime
    deprecated_at: Optional[datetime]


class AgentServiceAccount(_Row):
    """The Workspace service account headless pods run as (D12); the key is ciphertext, never API-facing."""
    workspace_ref: str
    service_account_id: UUID
    api_key_enc: str
    created_by: Optional[UUID]
    created_at: datetime


class ToolRule(_Row):
    id: UUID
    scope: RuleScope
    scope_ref: Optional[str]
    workspace_ref: Optional[str]
    user_id: Optional[UUID]
    service_account_id: Optional[UUID]
    effect: RuleEffect
    tool_glob: str
    arg_pattern: Optional[str]
    created_by: Optional[UUID]
    created_at: datetime
