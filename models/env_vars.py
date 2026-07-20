"""Pydantic models for hierarchical environment variables & secrets.

Backs the compute-owned ``compute.env_vars`` + ``compute.env_var_secrets``
tables (see docker/supabase/init/18-compute-schema.sql). An admin-managed
store at three levels — platform -> workspace -> project — that resolves by
inheritance (finer level wins) and injects into every compute-provisioned
container at spin-up.

WRITE-ONLY SECRETS: secret plaintext is NEVER returned by any API. The
``value`` field on :class:`EnvVar` is populated for plain vars only and is
always ``None`` for secrets; callers see ``is_set`` + ``type`` instead.
Plaintext is reconstructed only inside the compute service at spin-up.
"""

from datetime import datetime
from enum import Enum
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field


# ============================================================================
# Enums
# ============================================================================


class EnvScopeLevel(str, Enum):
    """The admin tier a stored row is owned by."""

    PLATFORM = "platform"
    WORKSPACE = "workspace"
    PROJECT = "project"


class EnvVarType(str, Enum):
    """Discriminator: plain values live in ``value``; secrets are
    envelope-encrypted in ``env_var_secrets`` and referenced by
    ``secret_ref`` (``value`` is NULL)."""

    PLAIN = "plain"
    SECRET = "secret"


class EnvTier(str, Enum):
    """Precedence tiers for resolution (top wins):

    ``system`` > ``project`` > ``workspace`` > ``platform``.

    ``system`` is the reserved/system-injected tier (lake creds, gateway
    keys, ``CATALYST_*``); it is surfaced by name only.
    """

    PLATFORM = "platform"
    WORKSPACE = "workspace"
    PROJECT = "project"
    SYSTEM = "system"


# ============================================================================
# Stored rows (API-facing — never carry secret plaintext)
# ============================================================================


class EnvVar(BaseModel):
    """A single stored row as returned by the API.

    ``value`` is the plaintext for plain vars and ALWAYS ``None`` for
    secrets. ``is_set`` reports whether a value/secret is stored.
    """

    id: UUID
    scope_level: EnvScopeLevel
    scope_ref: Optional[str] = None  # NULL for platform
    key: str
    type: EnvVarType
    value: Optional[str] = None  # plain only; None for secrets (write-only)
    is_set: bool
    enabled: bool
    description: Optional[str] = None
    created_by: Optional[UUID] = None
    updated_by: Optional[UUID] = None
    created_at: datetime
    updated_at: datetime


class EnvVarCreate(BaseModel):
    """Create payload. ``value`` is the plaintext (plain) or secret material
    (secret). Empty string is a REAL value, not an unset."""

    scope_level: EnvScopeLevel
    scope_ref: Optional[str] = None
    key: str
    type: EnvVarType = EnvVarType.PLAIN
    value: str = ""
    description: Optional[str] = None


class EnvVarUpdate(BaseModel):
    """Partial update. A supplied ``value`` overwrites (secret = replace)."""

    value: Optional[str] = None
    enabled: Optional[bool] = None
    description: Optional[str] = None


# ============================================================================
# Effective set (resolved — powers /env/effective and spin-up injection)
# ============================================================================


class EnvSource(BaseModel):
    """Where a resolved value came from (or a shadowed origin)."""

    level: EnvTier
    scope_ref: Optional[str] = None


class EffectiveEnvVar(BaseModel):
    """One entry in the merged effective set.

    ``value`` is masked for secrets and ``None`` for the system tier.
    ``shadows`` lists lower-precedence entries this value overrode.
    """

    key: str
    type: str  # "plain" | "secret" | "system-managed"
    value: Optional[str] = None
    source: EnvSource
    shadows: list[EnvSource] = Field(default_factory=list)
    system_managed: bool = False


class EffectiveEnvSet(BaseModel):
    """Response for ``GET /api/v1/env/effective``."""

    project: str
    entries: list[EffectiveEnvVar] = Field(default_factory=list)


# ============================================================================
# Injected view (what a specific running instance actually received)
# ============================================================================


class InjectedEnvEntry(BaseModel):
    """One variable injected into a running instance. ``value`` is populated
    for plain admin vars only; secrets and system vars are masked (None)."""

    key: str
    type: str  # "plain" | "secret" | "system"
    value: Optional[str] = None


class InjectedEnvView(BaseModel):
    """Response for the per-instance injected-env view."""

    instance_id: str
    injected: bool  # whether any per-instance env objects / pod env were found
    entries: list[InjectedEnvEntry] = Field(default_factory=list)
