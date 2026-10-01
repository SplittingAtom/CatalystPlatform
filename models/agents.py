"""Catalyst Agents control-plane models (spec fc2ee8af §3).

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

SLUG_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,127}$"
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


class SkillScope(str, Enum):
    PERSONAL = "personal"
    WORKSPACE = "workspace"
    CATALOG = "catalog"


class ApprovalMode(str, Enum):
    ASK_ON_WRITE = "ask-on-write"
    ASK_ALL = "ask-all"
    AUTO = "auto"


class RuleScope(str, Enum):
    PLATFORM = "platform"
    WORKSPACE = "workspace"
    USER = "user"


class RuleEffect(str, Enum):
    DENY = "deny"
    ASK = "ask"
    ALLOW = "allow"


class ApprovalStatus(str, Enum):
    PENDING = "pending"
    ALLOWED = "allowed"
    DENIED = "denied"
    EXPIRED = "expired"


class MessageKind(str, Enum):
    TEXT = "text"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    APPROVAL = "approval"
    ARTIFACT = "artifact"
    COMPACTION = "compaction"
    EVENT = "event"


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


class AgentSession(_Row):
    id: UUID
    runtime_id: Optional[UUID]
    workspace_ref: str
    user_id: Optional[UUID]
    service_account_id: Optional[UUID]
    agent_definition_id: Optional[UUID]
    agent_version: Optional[int]
    project_ref: Optional[str]
    title: Optional[str]
    status: str
    forked_from_message_id: Optional[UUID]
    created_at: datetime
    last_turn_at: Optional[datetime]


class AgentMessage(_Row):
    id: UUID
    session_id: UUID
    parent_message_id: Optional[UUID]
    turn_id: Optional[UUID]
    seq: int
    role: str
    kind: MessageKind
    content: dict[str, Any]
    blob_ref: Optional[str]
    usage: Optional[dict[str, Any]]
    created_at: datetime


class Skill(_Row):
    id: UUID
    scope: SkillScope
    owner_ref: Optional[str]
    workspace_ref: Optional[str]
    slug: str
    version: int
    frontmatter: dict[str, Any]
    bundle_ref: Optional[str]
    source: str
    created_by: Optional[UUID] = None
    created_at: datetime
    deprecated_at: Optional[datetime]


class McpRegistration(_Row):
    id: UUID
    scope: str
    owner_ref: str
    workspace_ref: str
    name: str
    url: str
    auth_kind: str
    tools_hash: Optional[str]
    tools_snapshot: Optional[Any]
    created_at: datetime
    updated_at: datetime


class McpConnection(_Row):
    """API-facing view: credentials are reported as presence only (write-only, D7)."""
    id: UUID
    registration_id: UUID
    workspace_ref: str
    user_id: Optional[UUID]
    service_account_id: Optional[UUID]
    issuer: Optional[str]
    has_access_token: bool
    has_refresh_token: bool
    has_api_key: bool
    scopes: list[str]
    expires_at: Optional[datetime]
    status: str
    consented_tools_hash: Optional[str]
    # D7 consent: tools the user exposed to the agent (readOnlyHint-only by default) and the
    # tools/list snapshot they consented to; a differing live snapshot hides the changed tools.
    exposed_tools: list[str] = Field(default_factory=list)
    consented_snapshot: Optional[Any] = None
    created_at: datetime
    updated_at: datetime


class McpConnectionSecrets(_Row):
    """Wake-time view (never API-facing): the envelope ciphertext per connection."""
    id: UUID
    registration_id: UUID
    status: str
    issuer: Optional[str]
    access_token_enc: Optional[str]
    refresh_token_enc: Optional[str]
    api_key_enc: Optional[str]
    scopes: list[str]
    expires_at: Optional[datetime]
    exposed_tools: list[str] = Field(default_factory=list)
    consented_tools_hash: Optional[str] = None
    consented_snapshot: Optional[Any] = None


class AgentServiceAccount(_Row):
    """The Workspace service account headless pods run as (D12); the key is ciphertext, never API-facing."""
    workspace_ref: str
    service_account_id: UUID
    api_key_enc: str
    created_by: Optional[UUID]
    created_at: datetime


class McpOAuthClient(_Row):
    """The control plane's OAuth client at one authorization server (D7); the secret is ciphertext."""
    id: UUID
    registration_id: UUID
    issuer: str
    client_id: str
    client_secret_enc: Optional[str]
    auth_method: str
    metadata: Optional[Any]
    created_at: datetime


class McpOAuthState(_Row):
    """An in-flight authorization request (single use, user-bound); verifier is ciphertext."""
    state: str
    registration_id: UUID
    workspace_ref: str
    user_id: UUID
    code_verifier_enc: str
    resource: Optional[str]
    scope_requested: Optional[str]
    issuer: Optional[str]
    token_endpoint: Optional[str]
    redirect_uri: str
    created_at: datetime
    expires_at: datetime


class AgentSettings(_Row):
    """One settings level (user-global, user-workspace or workspace defaults); None = unset."""
    default_agent_id: Optional[UUID] = None
    default_model: Optional[str] = None
    approval_mode: Optional[ApprovalMode] = None
    enabled_skills: Optional[list[UUID]] = None
    # skills the user turned OFF although their SKILL.md says default_enabled (any version id of the family)
    disabled_skills: Optional[list[UUID]] = None
    enabled_connections: Optional[list[UUID]] = None
    ui_prefs: Optional[dict[str, Any]] = None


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


class ApprovalRequest(_Row):
    id: UUID
    session_id: UUID
    turn_id: Optional[UUID]
    call_id: Optional[str]
    request_id: str
    tool: str
    args_hash_hmac: str
    args: dict[str, Any]
    risk: dict[str, Any]
    status: ApprovalStatus
    expires_at: datetime
    decided_by: Optional[UUID]
    decided_at: Optional[datetime]
    created_at: datetime


class MemoryFile(_Row):
    id: UUID
    workspace_ref: str
    path: str
    body_ref: str
    version: int
    size_bytes: Optional[int]
    updated_by: str
    created_at: datetime
    updated_at: datetime
