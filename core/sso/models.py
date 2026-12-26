"""Immutable SSO value types shared across the package."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping, Optional


@dataclass(frozen=True)
class Provider:
    id: str
    slug: str
    display_name: str
    tenant_id: str
    client_id: str
    access_claim: str = "roles"
    require_mfa: bool = False
    acrs_value: str = "c1"
    allowed_email_domains: tuple[str, ...] = ()
    jit_provisioning: bool = True
    max_session_hours: Optional[int] = 12
    enabled: bool = True
    managed_by: str = "console"
    kind: str = "entra"
    client_secret_enc: Optional[str] = field(default=None, repr=False)
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "Provider":
        return cls(
            id=str(row["id"]),
            slug=row["slug"],
            display_name=row["display_name"],
            tenant_id=str(row["tenant_id"]).lower(),
            client_id=row["client_id"],
            access_claim=row.get("access_claim") or "roles",
            require_mfa=bool(row.get("require_mfa")),
            acrs_value=row.get("acrs_value") or "c1",
            allowed_email_domains=tuple(d.lower() for d in (row.get("allowed_email_domains") or [])),
            jit_provisioning=bool(row.get("jit_provisioning", True)),
            max_session_hours=row.get("max_session_hours"),
            enabled=bool(row.get("enabled", True)),
            managed_by=row.get("managed_by") or "console",
            kind=row.get("kind") or "entra",
            client_secret_enc=row.get("client_secret_enc"),
            created_at=row.get("created_at"),
            updated_at=row.get("updated_at"),
        )


@dataclass(frozen=True)
class SsoUser:
    """The parts of ``public.users`` the SSO path needs."""

    id: str
    email: str
    display_name: Optional[str]
    is_active: bool
    is_super_admin: bool
    setup_super_admin: bool
    is_idp_managed: bool
    role_id: Optional[str]
    supabase_id: Optional[str]

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "SsoUser":
        return cls(
            id=str(row["id"]),
            email=row["email"],
            display_name=row.get("display_name"),
            is_active=bool(row.get("is_active")),
            is_super_admin=bool(row.get("is_super_admin")),
            setup_super_admin=bool(row.get("setup_super_admin")),
            is_idp_managed=bool(row.get("is_idp_managed")),
            role_id=str(row["role_id"]) if row.get("role_id") else None,
            supabase_id=str(row["supabase_id"]) if row.get("supabase_id") else None,
        )


@dataclass(frozen=True)
class VerifiedIdentity:
    """What Catalyst keeps from a validated ID token (never the token itself)."""

    subject: str                 # Entra oid
    tenant_id: str
    email: Optional[str]         # lower-cased address (see claims.address_of)
    email_verified: bool
    xms_edov: bool
    name: Optional[str]
    values: Optional[tuple[str, ...]]   # access values; None on a groups overage
    amr: tuple[str, ...] = ()
    acrs: tuple[str, ...] = ()
    auth_time: Optional[int] = None
    email_source: str = "none"   # email | upn | preferred_username | none


@dataclass(frozen=True)
class SessionRow:
    gotrue_session_id: str
    provider_id: str
    user_id: str
    expires_at: Optional[datetime]
    provider_enabled: bool
