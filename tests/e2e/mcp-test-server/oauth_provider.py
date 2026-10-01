"""In-memory OAuth 2.1 authorization server for the MCP test server.

Implements the ``mcp`` 2.x ``OAuthAuthorizationServerProvider`` protocol with
plain dict stores. Nothing here is durable or multi-process safe — it exists
only so Catalyst's MCP-connection feature can be exercised end to end.

The SDK owns the HTTP handlers (``/register``, ``/authorize`` validation,
``/token``, ``/revoke``); this module owns the state those handlers consult
plus the consent transaction used by the HTML approval page in ``server.py``.
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from typing import Final
from urllib.parse import parse_qs, urlparse

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

ACCESS_TOKEN_TTL_SECONDS: Final = 10 * 60
REFRESH_TOKEN_TTL_SECONDS: Final = 24 * 60 * 60
AUTH_CODE_TTL_SECONDS: Final = 5 * 60
CONSENT_TTL_SECONDS: Final = 10 * 60

VALID_SCOPES: Final[tuple[str, ...]] = ("read", "write")
DEFAULT_SCOPES: Final[tuple[str, ...]] = ("read",)

CONSENT_PATH: Final = "/authorize/consent"

# Redirect targets a dynamically registered client may use.
ALLOWED_HTTPS_REDIRECT_HOSTS: Final[frozenset[str]] = frozenset({"foundry.atom.splittingatom.io"})
ALLOWED_HTTP_REDIRECT_HOSTS: Final[frozenset[str]] = frozenset({"localhost", "127.0.0.1", "[::1]"})


@dataclass(frozen=True)
class PendingAuthorization:
    """An /authorize request waiting for the user to press Approve."""

    txn: str
    client_id: str
    client_name: str | None
    params: AuthorizationParams
    expires_at: float


def redirect_uri_allowed(uri: str) -> bool:
    """Policy for DCR redirect URIs: Foundry over https, or loopback over http."""
    parsed = urlparse(uri)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https":
        return host in ALLOWED_HTTPS_REDIRECT_HOSTS
    if parsed.scheme == "http":
        return host in ALLOWED_HTTP_REDIRECT_HOSTS or f"[{host}]" in ALLOWED_HTTP_REDIRECT_HOSTS
    return False


def _new_token() -> str:
    return secrets.token_urlsafe(32)


class InMemoryOAuthProvider:
    """OAuthAuthorizationServerProvider backed by in-memory dicts."""

    def __init__(self, issuer: str) -> None:
        self.issuer = issuer.rstrip("/")
        self.clients: dict[str, OAuthClientInformationFull] = {}
        self.pending: dict[str, PendingAuthorization] = {}
        self.auth_codes: dict[str, AuthorizationCode] = {}
        self.access_tokens: dict[str, AccessToken] = {}
        self.refresh_tokens: dict[str, RefreshToken] = {}

    # -- client registration ------------------------------------------------

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return self.clients.get(client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        for uri in client_info.redirect_uris or []:
            if not redirect_uri_allowed(str(uri)):
                raise RegistrationError(
                    "invalid_redirect_uri",
                    f"redirect_uri {uri} is not allowed (https://foundry.atom.splittingatom.io or http://localhost only)",
                )
        self.clients[client_info.client_id] = client_info

    # -- authorization + consent --------------------------------------------

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        """Park the request and send the browser to the consent page."""
        scopes = list(params.scopes) if params.scopes else list(DEFAULT_SCOPES)
        unknown = [s for s in scopes if s not in VALID_SCOPES]
        if unknown:
            raise AuthorizeError("invalid_scope", f"unknown scope(s): {', '.join(unknown)}")
        txn = _new_token()
        self.pending[txn] = PendingAuthorization(
            txn=txn,
            client_id=client.client_id,
            client_name=client.client_name,
            params=params.model_copy(update={"scopes": scopes}),
            expires_at=time.time() + CONSENT_TTL_SECONDS,
        )
        return f"{self.issuer}{CONSENT_PATH}?txn={txn}"

    def txn_from_consent_url(self, url: str) -> str | None:
        """Extract the consent transaction id from a URL this provider produced."""
        if not url.startswith(f"{self.issuer}{CONSENT_PATH}?"):
            return None
        values = parse_qs(urlparse(url).query).get("txn") or []
        return values[0] if values else None

    def get_pending(self, txn: str) -> PendingAuthorization | None:
        pending = self.pending.get(txn)
        if pending is None:
            return None
        if pending.expires_at < time.time():
            self.pending.pop(txn, None)
            return None
        return pending

    def approve(self, txn: str) -> str | None:
        """Mint an authorization code; return the client redirect URL (RFC 9207 ``iss``)."""
        pending = self.get_pending(txn)
        if pending is None:
            return None
        self.pending.pop(txn, None)
        params = pending.params
        code = _new_token()
        self.auth_codes[code] = AuthorizationCode(
            code=code,
            scopes=list(params.scopes or DEFAULT_SCOPES),
            expires_at=time.time() + AUTH_CODE_TTL_SECONDS,
            client_id=pending.client_id,
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=params.resource,
            subject="test-user",
        )
        return construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state, iss=self.issuer)

    def deny(self, txn: str) -> str | None:
        pending = self.get_pending(txn)
        if pending is None:
            return None
        self.pending.pop(txn, None)
        params = pending.params
        return construct_redirect_uri(
            str(params.redirect_uri),
            error="access_denied",
            error_description="The user denied the request",
            state=params.state,
            iss=self.issuer,
        )

    # -- token issuance -----------------------------------------------------

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        return self.auth_codes.get(authorization_code)

    def _issue(self, client_id: str, scopes: list[str], resource: str | None, subject: str | None) -> OAuthToken:
        now = int(time.time())
        access = AccessToken(
            token=_new_token(),
            client_id=client_id,
            scopes=list(scopes),
            expires_at=now + ACCESS_TOKEN_TTL_SECONDS,
            resource=resource,
            subject=subject,
            claims={"iss": self.issuer},
        )
        refresh = RefreshToken(
            token=_new_token(),
            client_id=client_id,
            scopes=list(scopes),
            expires_at=now + REFRESH_TOKEN_TTL_SECONDS,
            resource=resource,
            subject=subject,
        )
        self.access_tokens[access.token] = access
        self.refresh_tokens[refresh.token] = refresh
        return OAuthToken(
            access_token=access.token,
            token_type="Bearer",
            expires_in=ACCESS_TOKEN_TTL_SECONDS,
            scope=" ".join(scopes),
            refresh_token=refresh.token,
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        if self.auth_codes.pop(authorization_code.code, None) is None:
            raise TokenError("invalid_grant", "authorization code already used")
        return self._issue(
            client.client_id, authorization_code.scopes, authorization_code.resource, authorization_code.subject
        )

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        return self.refresh_tokens.get(refresh_token)

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        if self.refresh_tokens.pop(refresh_token.token, None) is None:
            raise TokenError("invalid_grant", "refresh token already rotated")
        return self._issue(client.client_id, scopes, refresh_token.resource, refresh_token.subject)

    async def load_access_token(self, token: str) -> AccessToken | None:
        access = self.access_tokens.get(token)
        if access is None:
            return None
        if access.expires_at is not None and access.expires_at < int(time.time()):
            self.access_tokens.pop(token, None)
            return None
        return access

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        self.access_tokens.pop(token.token, None)
        self.refresh_tokens.pop(token.token, None)
