"""Token introspection response contract (CAT-197).

Pure functions that turn a resolved principal into the RFC 7662-shaped
response of ``POST /auth/introspect``. Nothing here validates credentials:
the API layer resolves a credential through the same path the auth
middleware uses (so both share one cache), then calls ``active_response`` or
``inactive_response``.

The wire contract is documented and versioned in
``docs/external-integration/auth-introspection.md``. Bump ``CONTRACT_VERSION``
(and the doc) on any breaking change to the response shape.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from core.api_keys import PERSONAL_KEY_PREFIX, SERVICE_KEY_PREFIX
from core.oauth.tokens import ACCESS_PREFIX as MCP_ACCESS_TOKEN_PREFIX
from core.oauth.tokens import FAMILY_PREFIX as MCP_TOKEN_FAMILY_PREFIX
from core.oauth.tokens import INTERNAL_PREFIX as MCP_INTERNAL_TOKEN_PREFIX
from core.permissions import PERMISSION_SEPARATOR, authorize
from models.auth import CurrentUser

CONTRACT_VERSION = "1"

# Credentials longer than this are rejected as inactive without any lookup.
# Real JWTs from GoTrue are ~1 KB; API keys are well under 100 bytes.
MAX_CREDENTIAL_LENGTH = 8192


class TokenType(str, Enum):
    """The kind of credential that was introspected (``token_type``)."""

    JWT = "jwt"
    SERVICE_KEY = "service_key"
    PERSONAL_KEY = "personal_key"
    # An access token from MCP sign-in (CAT-357). Additive under version 1.
    MCP_OAUTH = "mcp_oauth"
    # The internal token an MCP server exchanges a sign-in token for (CAT-358).
    MCP_INTERNAL = "mcp_internal"


class PrincipalType(str, Enum):
    """Who the credential belongs to (``principal_type``)."""

    USER = "user"
    SERVICE_ACCOUNT = "service_account"


def classify_credential(credential: str) -> TokenType:
    """Classify a credential by its prefix. Anything unprefixed is a JWT."""
    if credential.startswith(SERVICE_KEY_PREFIX):
        return TokenType.SERVICE_KEY
    if credential.startswith(PERSONAL_KEY_PREFIX):
        return TokenType.PERSONAL_KEY
    if credential.startswith(MCP_ACCESS_TOKEN_PREFIX):
        return TokenType.MCP_OAUTH
    if credential.startswith(MCP_INTERNAL_TOKEN_PREFIX):
        return TokenType.MCP_INTERNAL
    return TokenType.JWT


def is_unintrospectable_oauth_value(credential: str) -> bool:
    """A refresh token or authorization code of MCP sign-in (or anything else
    in the ``cmcp_`` family that is not a token to call a server with).

    Never active here: introspection answers for access and internal tokens.
    """
    return credential.startswith(MCP_TOKEN_FAMILY_PREFIX) and not credential.startswith(
        (MCP_ACCESS_TOKEN_PREFIX, MCP_INTERNAL_TOKEN_PREFIX))


def is_plausible_credential(credential: Optional[str]) -> bool:
    """Cheap pre-check before any lookup: non-empty, bounded, printable ASCII."""
    if not credential or len(credential) > MAX_CREDENTIAL_LENGTH:
        return False
    return credential.isascii() and credential.isprintable() and " " not in credential


def inactive_response() -> dict[str, Any]:
    """The only response for an inactive credential, whatever the reason.

    Expired, revoked, malformed, unknown and deactivated all produce exactly
    this, so the response never reveals why a credential is inactive.
    """
    return {"active": False}


def granted_scope(user: CurrentUser, module_actions: dict[str, tuple[str, ...]]) -> tuple[str, ...]:
    """Every ``module:action`` the user holds, sorted.

    Built by asking ``authorize()`` about each declared action, so the scope
    can never disagree with enforcement.
    """
    granted = (
        f"{module}{PERMISSION_SEPARATOR}{action}"
        for module, actions in module_actions.items()
        for action in actions
    )
    return tuple(sorted(p for p in granted if authorize(user, p)))


def active_response(
    user: CurrentUser,
    token_type: TokenType,
    module_actions: dict[str, tuple[str, ...]],
    exp: Optional[int] = None,
) -> dict[str, Any]:
    """The response for an active credential.

    Args:
        user: The principal the credential resolved to.
        token_type: What kind of credential was presented.
        module_actions: Registered modules and their declared actions.
        exp: Credential expiry (Unix seconds), when known (JWTs and MCP
            sign-in tokens).
    """
    principal_type = (
        PrincipalType.SERVICE_ACCOUNT if user.is_service_account else PrincipalType.USER
    )
    response: dict[str, Any] = {
        "active": True,
        "ver": CONTRACT_VERSION,
        "token_type": token_type.value,
        "sub": str(user.id),
        "principal_type": principal_type.value,
        "email": user.email,
        "display_name": user.display_name,
        "is_super_admin": user.is_super_admin,
        "groups": [{"id": str(g.id), "name": g.name} for g in user.groups],
        "permissions": {m: level.value for m, level in sorted(user.effective_permissions.root.items())},
        "scope": " ".join(granted_scope(user, module_actions)),
    }
    if exp is not None:
        response["exp"] = int(exp)
    return response


def mcp_oauth_response(
    user: CurrentUser,
    module_actions: dict[str, tuple[str, ...]],
    *,
    exp: int,
    aud: str,
    client_id: str,
    oauth_scope: tuple[str, ...],
    token_type: TokenType = TokenType.MCP_OAUTH,
) -> dict[str, Any]:
    """The response for an active MCP sign-in access token.

    ``user`` is already narrowed (``core.oauth.principal``). On top of the
    common fields: ``aud`` (the one MCP server the token is for), ``client_id``
    (the application it was issued to) and ``oauth_scope`` (what the person
    consented to). ``scope`` keeps its meaning: the ``module:action``
    permissions this credential holds.
    """
    response = active_response(user, token_type, module_actions, exp=exp)
    response["is_super_admin"] = False
    response["aud"] = aud
    response["client_id"] = client_id
    response["oauth_scope"] = " ".join(sorted(oauth_scope))
    return response
