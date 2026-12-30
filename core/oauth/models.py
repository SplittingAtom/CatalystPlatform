"""Immutable value types for the authorization server."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping, Optional

KIND_METADATA_DOCUMENT = "metadata_document"
KIND_PRE_REGISTERED = "pre_registered"
KIND_DYNAMIC = "dynamic"

# What a token is issued for. Each has its own off switch (CAT-369).
RESOURCE_MCP = "mcp"
RESOURCE_WEB = "web"
RESOURCE_KINDS = (RESOURCE_MCP, RESOURCE_WEB)


def _scope(value: Any) -> tuple[str, ...]:
    return tuple(sorted(set(value or ())))


@dataclass(frozen=True)
class Resource:
    id: str
    slug: str
    resource: str
    display_name: str
    scopes: tuple[str, ...]
    service_account_id: Optional[str]
    enabled: bool
    kind: str = RESOURCE_MCP

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "Resource":
        return cls(
            id=str(row["id"]), slug=row["slug"], resource=row["resource"],
            display_name=row["display_name"], scopes=_scope(row["scopes"]),
            service_account_id=str(row["service_account_id"]) if row.get("service_account_id") else None,
            enabled=bool(row["enabled"]), kind=row["kind"],
        )


@dataclass(frozen=True)
class Client:
    id: str            # row id (uuid): what audit entries and grants refer to
    client_id: str     # what the client presents
    kind: str
    client_name: Optional[str]
    client_uri: Optional[str]
    redirect_uris: tuple[str, ...]
    blocked: bool
    metadata: Optional[Mapping[str, Any]] = field(default=None, repr=False)
    metadata_fetched_at: Optional[datetime] = None
    metadata_expires_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    last_used_at: Optional[datetime] = None

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "Client":
        return cls(
            id=str(row["id"]), client_id=row["client_id"], kind=row["kind"],
            client_name=row.get("client_name"), client_uri=row.get("client_uri"),
            redirect_uris=tuple(row.get("redirect_uris") or ()), blocked=bool(row["blocked"]),
            metadata=row.get("metadata"), metadata_fetched_at=row.get("metadata_fetched_at"),
            metadata_expires_at=row.get("metadata_expires_at"), created_at=row.get("created_at"),
            last_used_at=row.get("last_used_at"),
        )


@dataclass(frozen=True)
class Grant:
    id: str
    user_id: str
    oauth_client_id: str
    resource: str
    scope: tuple[str, ...]
    consented_at: datetime
    expires_at: datetime
    last_used_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None
    revoked_reason: Optional[str] = None

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "Grant":
        return cls(
            id=str(row["id"]), user_id=str(row["user_id"]), oauth_client_id=str(row["oauth_client_id"]),
            resource=row["resource"], scope=_scope(row["scope"]), consented_at=row["consented_at"],
            expires_at=row["expires_at"], last_used_at=row.get("last_used_at"),
            revoked_at=row.get("revoked_at"), revoked_reason=row.get("revoked_reason"),
        )

    def covers(self, scope: Any) -> bool:
        return set(scope) <= set(self.scope)


@dataclass(frozen=True)
class GrantView:
    """A grant with its client and person, for the Connected applications lists."""

    grant: Grant
    client_id: str
    client_name: Optional[str]
    client_kind: str
    client_blocked: bool
    user_email: Optional[str]


@dataclass(frozen=True)
class RedeemedCode:
    """What an authorization code was issued for (returned once, on redemption)."""

    grant_id: str
    family_id: str
    user_id: str
    oauth_client_id: str
    client_id: str
    resource: str
    redirect_uri: str
    scope: tuple[str, ...]
    code_challenge: str


@dataclass(frozen=True)
class CodeResult:
    """status: ok | unknown | expired | reused | inactive (grant, person or client)."""

    status: str
    code: Optional[RedeemedCode] = None

    @property
    def ok(self) -> bool:
        return self.status == "ok"


@dataclass(frozen=True)
class IssuedTokens:
    """Plain token values. They exist only here and in the response to the client."""

    grant_id: str
    scope: tuple[str, ...]
    access_token: str = field(repr=False)
    access_expires_at: datetime = field(repr=False)
    refresh_token: str = field(repr=False)
    refresh_expires_at: datetime = field(repr=False)


@dataclass(frozen=True)
class RotationResult:
    """status: ok | unknown | expired | reused | revoked | client_mismatch | resource_mismatch |
    inactive | scope. Only ``ok`` spends the token; ``reused`` ends the grant."""

    status: str
    tokens: Optional[IssuedTokens] = None
    grant_id: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.status == "ok"


@dataclass(frozen=True)
class InternalToken:
    """The outcome of a token exchange (CAT-358).

    status: ok | unknown (the sign-in token is not live) | wrong_server (the
    caller is not the MCP server the token was issued for).
    """

    status: str
    token: Optional[str] = field(default=None, repr=False)
    expires_at: Optional[datetime] = None
    scope: tuple[str, ...] = ()
    grant_id: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.status == "ok"


@dataclass(frozen=True)
class TokenInfo:
    """A live access or internal token, resolved for introspection or the middleware."""

    token_id: str
    kind: str
    grant_id: str
    user_id: str
    oauth_client_id: str
    client_id: str
    resource: str
    scope: tuple[str, ...]
    expires_at: datetime
    parent_id: Optional[str] = None
