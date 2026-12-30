"""The authorization server: OAuth 2.1 for the MCP servers (spec section 4.2).

One object, no HTTP: the routes in ``api/routes/oauth.py`` translate requests
into these calls and results into responses. Three kinds of outcome:

* a URL to send the browser to (the consent page, or back to the client);
* ``AuthorizeRefused``: an authorization request that must not be redirected,
  because the client or its redirect address is not trusted yet;
* ``OAuthError``: an RFC 6749 error body for the token-side endpoints.

Grants: authorization code with PKCE (S256 only) and refresh. Public clients
only. Every token is bound to one resource (RFC 8707), one client, one person.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Mapping, Optional, Sequence
from urllib.parse import urlencode, urlsplit

from core.oauth import client_metadata, uris
from core.oauth.client_metadata import ClientDocument, MetadataError
from core.oauth.errors import (AuthorizeRefused, OAuthError, invalid_client, invalid_grant, invalid_request,
                               invalid_scope, invalid_target)
from core.oauth.models import (KIND_DYNAMIC, KIND_METADATA_DOCUMENT, RESOURCE_MCP, RESOURCE_WEB, Client,
                               IssuedTokens, Resource)
from core.oauth.pending import PendingStore
from core.oauth.settings import CODE_TTL_SECONDS, INTERNAL_TOKEN_TTL_SECONDS, Deployment, OAuthSettings
from models.auth import AuditEventType

logger = logging.getLogger(__name__)

from core.oauth.principal import SCOPE_READ, SCOPE_WRITE  # noqa: E402,F401  (one definition)
AUTHORIZE_PARAMS = ("response_type", "client_id", "redirect_uri", "scope", "state", "code_challenge",
                    "code_challenge_method", "resource")
GRANT_AUTHORIZATION_CODE = "authorization_code"
GRANT_REFRESH_TOKEN = "refresh_token"
# RFC 8693. Not advertised in the metadata: it is for the MCP servers, with
# their service credential, and no public client can use it.
GRANT_TOKEN_EXCHANGE = "urn:ietf:params:oauth:grant-type:token-exchange"
TOKEN_TYPE_ACCESS = "urn:ietf:params:oauth:token-type:access_token"

Fetcher = Callable[[str, Deployment], Awaitable[ClientDocument]]


@dataclass(frozen=True)
class Caller:
    """Who is on the other end of a request, for audit rows and nothing else."""

    ip_address: Optional[str] = None
    user_agent: Optional[str] = None

    @property
    def meta(self) -> dict[str, Optional[str]]:
        return {"ip_address": self.ip_address, "user_agent": (self.user_agent or "")[:300] or None}


class ConsentError(Exception):
    """code: request_expired | client_blocked | consent_required | disabled | invalid_request"""

    def __init__(self, code: str, message: str, status: int) -> None:
        super().__init__(code)
        self.code, self.message, self.status = code, message, status


def with_params(url: str, params: Mapping[str, str]) -> str:
    """Append query parameters, keeping any the address already has."""
    separator = "&" if urlsplit(url).query else "?"
    return f"{url}{separator}{urlencode(params)}"


def pkce_matches(verifier: str, challenge: str) -> bool:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return hmac.compare_digest(computed, challenge)


# The parameter of each grant that names an existing connection.
_CREDENTIAL_PARAMETER = {GRANT_AUTHORIZATION_CODE: "code", GRANT_REFRESH_TOKEN: "refresh_token",
                         GRANT_TOKEN_EXCHANGE: "subject_token"}


def _switched_off(kind: str) -> str:
    what = "web applications" if kind == RESOURCE_WEB else "MCP"
    return f"Sign-in for {what} is switched off."


class AuthorizationServer:
    def __init__(self, *, repository: Any, settings: Callable[[], OAuthSettings], deployment: Deployment,
                 pending: Callable[[], PendingStore],
                 fetcher: Fetcher = client_metadata.fetch_client_document,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self._repo = repository
        self._settings = settings
        self._deployment = deployment
        self._pending = pending
        self._fetch = fetcher
        self._now = clock

    # -- discovery ---------------------------------------------------------
    def metadata(self) -> Optional[dict[str, Any]]:
        """RFC 8414 document, or None while sign-in is switched off for everything."""
        settings = self._settings()
        if not settings.any_enabled:
            return None
        issuer = self._deployment.issuer
        document: dict[str, Any] = {
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/oauth/authorize",
            "token_endpoint": f"{issuer}/oauth/token",
            "revocation_endpoint": f"{issuer}/oauth/revoke",
            "response_types_supported": ["code"],
            "response_modes_supported": ["query"],
            "grant_types_supported": [GRANT_AUTHORIZATION_CODE, GRANT_REFRESH_TOKEN],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "revocation_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": self._all_scopes(),
            "client_id_metadata_document_supported": True,
            "authorization_response_iss_parameter_supported": True,
        }
        if settings.dynamic_registration:  # never a null: absent when off
            document["registration_endpoint"] = f"{issuer}/oauth/register"
        return document

    def _all_scopes(self) -> list[str]:
        try:
            found = {s for r in self._repo.list_resources() if r.enabled for s in r.scopes}
        except Exception as exc:
            logger.warning("resource list unavailable for metadata: %s", type(exc).__name__)
            found = set()
        return sorted(found or {SCOPE_READ, SCOPE_WRITE})

    # -- clients -----------------------------------------------------------
    # The repository is blocking (psycopg2) and the metadata fetch is async, so
    # this path hops to a worker thread for every database call.
    async def resolve_client(self, client_id: object, caller: Caller) -> Client:
        """The client this id names, fetching its metadata document when it is
        one and our copy is missing or stale. Raises ``AuthorizeRefused``."""
        if not isinstance(client_id, str) or not client_id or len(client_id) > uris.MAX_URI:
            raise AuthorizeRefused("invalid_client", "The request names no client.")
        is_document = client_metadata.is_document_client_id(client_id, self._deployment)
        if not is_document and uris.looks_like_url(client_id):
            raise AuthorizeRefused("invalid_client", "The client address is not a valid https address "
                                                     "of a client metadata document.")
        known = await asyncio.to_thread(self._repo.get_client, client_id)
        if known is not None and known.blocked:
            await asyncio.to_thread(self._refused, "authorize", "client_blocked", caller, client=known)
            raise AuthorizeRefused("client_blocked", "An administrator has blocked this application.", 403)
        if not is_document:
            if known is None:
                raise AuthorizeRefused("invalid_client", "This application is not registered.")
            return known
        if (known is not None and known.kind == KIND_METADATA_DOCUMENT and known.metadata_expires_at
                and known.metadata_expires_at > self._now()):
            return known
        try:
            document = await self._fetch(client_id, self._deployment)
        except MetadataError as exc:
            await asyncio.to_thread(self._refused, "authorize", f"client_metadata_{exc.code}", caller,
                                    client=known)
            raise AuthorizeRefused(
                "client_metadata_unavailable",
                "The application's metadata document could not be fetched or is not valid.") from None
        client, _ = await asyncio.to_thread(lambda: self._repo.save_metadata_client(
            client_id=client_id, client_name=document.client_name, client_uri=document.client_uri,
            redirect_uris=document.redirect_uris, metadata=dict(document.document),
            expires_at=self._now() + timedelta(seconds=document.cache_seconds), **caller.meta))
        if client.blocked:
            raise AuthorizeRefused("client_blocked", "An administrator has blocked this application.", 403)
        return client

    # -- authorization endpoint --------------------------------------------
    async def start_authorization(self, params: Mapping[str, Sequence[str]], caller: Caller) -> str:
        """Validate an authorization request. Returns the address to send the
        browser to: the consent page, or the client's redirect address with an
        error. Raises ``AuthorizeRefused`` while the redirect address is not
        yet known to be the client's own."""
        # Before the client is looked at, so that nothing is fetched on behalf of
        # an application whose switch is off.
        await asyncio.to_thread(self._check_switch, (params.get("resource") or [None])[0])
        if any(len(params.get(name, ())) > 1 for name in AUTHORIZE_PARAMS):
            raise AuthorizeRefused("invalid_request", "A parameter was sent more than once.")
        request = {name: (params.get(name) or [None])[0] for name in AUTHORIZE_PARAMS}
        client = await self.resolve_client(request["client_id"], caller)
        return await asyncio.to_thread(self._check_and_park, client, request, caller)

    def _check_and_park(self, client: Client, request: Mapping[str, Optional[str]], caller: Caller) -> str:
        get = request.get
        redirect_uri = get("redirect_uri")
        if not isinstance(redirect_uri, str) or not redirect_uri or len(redirect_uri) > uris.MAX_URI \
                or not uris.redirect_uri_matches(redirect_uri, client.redirect_uris):
            self._refused("authorize", "redirect_uri_mismatch", caller, client=client)
            raise AuthorizeRefused("invalid_redirect_uri",
                                   "The return address is not one this application registered.")

        # From here the redirect address is the client's: errors go back to it.
        state = get("state")
        if state is not None and len(state) > uris.MAX_STATE:
            return self._client_error(redirect_uri, None, "invalid_request", "state is too long.")

        def fail(error: str, description: str, reason: str) -> str:
            self._refused("authorize", reason, caller, client=client)
            return self._client_error(redirect_uri, state, error, description)

        if get("response_type") != "code":
            return fail("unsupported_response_type", "Only response_type=code is supported.", "response_type")
        if not uris.is_code_challenge(get("code_challenge")):
            return fail("invalid_request", "A PKCE code_challenge is required.", "pkce_missing")
        if get("code_challenge_method") != "S256":
            return fail("invalid_request", "code_challenge_method must be S256.", "pkce_method")
        resource = self._known_resource(get("resource"))
        if resource is None:
            return fail("invalid_target", "The resource parameter is required and must name a "
                                          "registered server exactly.", "resource")
        scope = self._requested_scope(get("scope"), resource)
        if scope is None:
            return fail("invalid_scope", "The scope is not offered by this resource.", "scope")

        request_id = self._pending_store().put({
            "oauth_client_id": client.id, "client_id": client.client_id, "redirect_uri": redirect_uri,
            "resource": resource.resource, "scope": list(scope), "state": state,
            "code_challenge": get("code_challenge")})
        return with_params(f"{self._deployment.ui_base_url}/oauth/consent", {"request": request_id})

    def _check_switch(self, resource: object) -> None:
        """Refuse while sign-in is off for what is asked for. An address that is
        not registered counts as an MCP server, the stricter reading."""
        settings = self._settings()
        found = self._known_resource(resource) if settings.any_enabled else None
        kind = found.kind if found else RESOURCE_MCP
        if not settings.allows(kind):
            raise AuthorizeRefused("disabled", _switched_off(kind), 404)

    def _known_resource(self, value: object) -> Optional[Resource]:
        if not uris.is_valid_resource(value):
            return None
        resource = self._repo.get_resource(value)
        return resource if resource is not None and resource.enabled else None

    @staticmethod
    def _requested_scope(raw: object, resource: Resource) -> Optional[tuple[str, ...]]:
        """None when malformed or not offered. No scope asks for the least: read."""
        scope = uris.parse_scope(raw)
        if scope is None or not set(scope) <= set(resource.scopes):
            return None
        if scope:
            return scope
        return (SCOPE_READ,) if SCOPE_READ in resource.scopes else tuple(resource.scopes[:1])

    def _client_error(self, redirect_uri: str, state: Optional[str], error: str, description: str) -> str:
        params = {"error": error, "error_description": description}
        if state is not None:
            params["state"] = state
        params["iss"] = self._deployment.issuer  # RFC 9207, on errors too
        return with_params(redirect_uri, params)

    # -- consent -----------------------------------------------------------
    def describe_request(self, request_id: object, user_id: str) -> dict[str, Any]:
        """What the consent page shows. Reads the request without spending it."""
        pending, client, resource = self._load_pending(request_id)
        grant = self._repo.get_live_grant(user_id, client.id, resource.resource)
        scope = tuple(pending["scope"])
        redirect_uri = pending["redirect_uri"]
        verified = client.kind == KIND_METADATA_DOCUMENT
        return {
            "client": {
                # For a metadata-document client the id IS the address the
                # document was fetched from: that, not the name, is verified.
                "name": client.client_name,
                "kind": client.kind,
                "client_id": client.client_id,
                "verified_host": (urlsplit(client.client_id).hostname if verified else None),
                "client_uri": client.client_uri,
                "first_seen_at": client.created_at.isoformat() if client.created_at else None,
            },
            "redirect_uri": redirect_uri,
            "redirect_host": uris.redirect_host(redirect_uri),
            "redirect_is_loopback": uris.is_loopback_redirect(redirect_uri),
            "resource": {"name": resource.display_name, "address": resource.resource},
            "scope": list(scope),
            "already_granted": list(grant.scope) if grant else [],
            "consent_required": not (grant is not None and grant.covers(scope)),
        }

    def decide(self, request_id: object, user_id: str, decision: str, caller: Caller) -> str:
        """approve | deny | continue (remembered consent only). Returns the
        address to send the browser to. The request is spent exactly once."""
        if decision not in ("approve", "deny", "continue"):
            raise ConsentError("invalid_request", "Unknown decision.", 400)
        pending, client, resource = self._load_pending(request_id)
        scope = tuple(pending["scope"])
        redirect_uri, state = pending["redirect_uri"], pending.get("state")
        if decision == "continue":
            grant = self._repo.get_live_grant(user_id, client.id, resource.resource)
            if grant is None or not grant.covers(scope):
                raise ConsentError("consent_required", "This application needs your approval.", 409)
        if self._pending_store().take(request_id) is None:  # decided elsewhere meanwhile
            raise ConsentError("request_expired", "This sign-in request has expired. Start again from "
                                                  "the application.", 410)
        if decision == "deny":
            self._repo.audit(AuditEventType.OAUTH_CONSENT_DENIED, user_id=user_id,
                             details={"oauth_client_id": client.id, "resource": resource.resource,
                                      "scope": list(scope)}, **caller.meta)
            return self._client_error(redirect_uri, state, "access_denied", "The person declined.")
        if decision == "approve":
            grant = self._repo.record_consent(
                user_id=user_id, oauth_client_id=client.id, resource=resource.resource, scope=scope,
                lifetime_seconds=self._settings().grant_ttl_seconds, **caller.meta)
        code = self._repo.create_authorization_code(
            grant_id=grant.id, redirect_uri=redirect_uri, scope=scope,
            code_challenge=pending["code_challenge"], ttl_seconds=CODE_TTL_SECONDS)
        params = {"code": code}
        if state is not None:
            params["state"] = state
        params["iss"] = self._deployment.issuer
        return with_params(redirect_uri, params)

    def _load_pending(self, request_id: object) -> tuple[dict[str, Any], Client, Resource]:
        settings = self._settings()
        if not settings.any_enabled:
            raise ConsentError("disabled", _switched_off(RESOURCE_MCP), 404)
        pending = self._pending_store().peek(request_id)
        if pending is None:
            raise ConsentError("request_expired", "This sign-in request has expired. Start again from "
                                                  "the application.", 410)
        client = self._repo.get_client_by_id(pending["oauth_client_id"])
        resource = self._known_resource(pending["resource"])
        if client is None or resource is None:
            raise ConsentError("request_expired", "This sign-in request is no longer valid.", 410)
        if not settings.allows(resource.kind):
            raise ConsentError("disabled", _switched_off(resource.kind), 404)
        if client.blocked:
            raise ConsentError("client_blocked", "An administrator has blocked this application.", 403)
        return pending, client, resource

    def _pending_store(self) -> PendingStore:
        try:
            return self._pending()
        except Exception as exc:
            logger.error("pending-request store unavailable: %s", type(exc).__name__)
            raise AuthorizeRefused("unavailable", "Sign-in is temporarily unavailable.", 503) from None

    # -- token endpoint ----------------------------------------------------
    def token(self, form: Mapping[str, str], caller: Caller,
              service_account_id: Optional[str] = None) -> dict[str, Any]:
        """``service_account_id``: the service account the request authenticated
        as, if any. Only the token exchange uses it."""
        grant_type = form.get("grant_type")
        settings = self._require_enabled(form.get(_CREDENTIAL_PARAMETER.get(grant_type, "")))
        if grant_type == GRANT_TOKEN_EXCHANGE:
            return self._exchange_token(form, caller, service_account_id)
        if grant_type == GRANT_AUTHORIZATION_CODE:
            issued = self._exchange_code(form, settings, caller)
        elif grant_type == GRANT_REFRESH_TOKEN:
            issued = self._refresh(form, settings, caller)
        else:
            raise OAuthError("unsupported_grant_type", "Supported: authorization_code, refresh_token.")
        return {
            "access_token": issued.access_token,
            "token_type": "Bearer",
            "expires_in": max(int((issued.access_expires_at - self._now()).total_seconds()), 1),
            "refresh_token": issued.refresh_token,
            "scope": uris.format_scope(issued.scope),
        }

    def _exchange_token(self, form: Mapping[str, str], caller: Caller,
                        service_account_id: Optional[str]) -> dict[str, Any]:
        """RFC 8693, for one purpose (D2): an MCP server trades the sign-in
        token it has just validated for an internal token to call Catalyst
        with. The sign-in token itself is never forwarded."""
        if not service_account_id:
            self._refused("token", "exchange_unauthenticated", caller)
            raise invalid_client("Token exchange needs the MCP server's own service credential.")
        subject = form.get("subject_token")
        if not subject or form.get("subject_token_type") != TOKEN_TYPE_ACCESS:
            raise invalid_request("subject_token and subject_token_type "
                                  "(urn:ietf:params:oauth:token-type:access_token) are required.")
        if form.get("requested_token_type") not in (None, TOKEN_TYPE_ACCESS):
            raise invalid_request("Only access tokens can be requested.")
        if form.get("actor_token") or form.get("scope"):
            raise invalid_request("actor_token and scope are not supported: the internal token "
                                  "carries the scope of the sign-in token.")
        result = self._repo.issue_internal_token(subject, service_account_id=service_account_id,
                                                 ttl_seconds=INTERNAL_TOKEN_TTL_SECONDS)
        if result.status == "wrong_server":
            self._refused("token", "exchange_wrong_server", caller, grant_id=result.grant_id)
            raise invalid_target("This token was not issued for the calling server.")
        if not result.ok:
            self._refused("token", "exchange_subject_inactive", caller)
            raise invalid_grant()
        return {
            "access_token": result.token,
            "issued_token_type": TOKEN_TYPE_ACCESS,
            "token_type": "Bearer",
            "expires_in": max(int((result.expires_at - self._now()).total_seconds()), 1),
            "scope": uris.format_scope(result.scope),
        }

    def _exchange_code(self, form: Mapping[str, str], settings: OAuthSettings, caller: Caller) -> IssuedTokens:
        client_id, code = form.get("client_id"), form.get("code")
        redirect_uri, verifier, resource = form.get("redirect_uri"), form.get("code_verifier"), form.get("resource")
        if not client_id:
            raise invalid_request("client_id is required.")
        if not code or not redirect_uri:
            raise invalid_request("code and redirect_uri are required.")
        if not uris.is_code_verifier(verifier):
            raise invalid_request("A PKCE code_verifier is required.")
        if not resource:
            raise invalid_target("The resource parameter is required.")

        result = self._repo.redeem_authorization_code(code)
        if not result.ok:
            self._refused("token", f"code_{result.status}", caller)
            raise invalid_grant()
        redeemed = result.code
        # The code is spent whatever happens next: a failed check does not give a second try.
        if redeemed.client_id != client_id:
            self._refused("token", "code_client_mismatch", caller, grant_id=redeemed.grant_id)
            raise invalid_grant()
        if redeemed.redirect_uri != redirect_uri:
            self._refused("token", "code_redirect_mismatch", caller, grant_id=redeemed.grant_id)
            raise invalid_grant()
        if redeemed.resource != resource:
            self._refused("token", "code_resource_mismatch", caller, grant_id=redeemed.grant_id)
            raise invalid_target()
        if not pkce_matches(verifier, redeemed.code_challenge):
            self._refused("token", "pkce_mismatch", caller, grant_id=redeemed.grant_id)
            raise invalid_grant()
        issued = self._repo.issue_tokens(
            grant_id=redeemed.grant_id, family_id=redeemed.family_id, scope=redeemed.scope,
            access_ttl_seconds=settings.access_ttl_seconds, refresh_ttl_seconds=settings.refresh_ttl_seconds,
            **caller.meta)
        if issued is None:
            self._refused("token", "grant_inactive", caller, grant_id=redeemed.grant_id)
            raise invalid_grant()
        return issued

    def _refresh(self, form: Mapping[str, str], settings: OAuthSettings, caller: Caller) -> IssuedTokens:
        client_id, refresh_token = form.get("client_id"), form.get("refresh_token")
        if not client_id:
            raise invalid_request("client_id is required.")
        if not refresh_token:
            raise invalid_request("refresh_token is required.")
        scope = uris.parse_scope(form.get("scope"))
        if scope is None:
            raise invalid_scope()
        result = self._repo.rotate_refresh_token(
            refresh_token, client_id=client_id, scope=scope or None, resource=form.get("resource") or None,
            access_ttl_seconds=settings.access_ttl_seconds, refresh_ttl_seconds=settings.refresh_ttl_seconds,
            max_grant_age_seconds=settings.grant_ttl_seconds, **caller.meta)
        if result.ok:
            return result.tokens
        self._refused("token", f"refresh_{result.status}", caller, grant_id=result.grant_id)
        if result.status == "scope":
            raise invalid_scope()
        if result.status == "resource_mismatch":
            raise invalid_target()
        raise invalid_grant()

    # -- revocation (RFC 7009) ---------------------------------------------
    def revoke(self, form: Mapping[str, str], caller: Caller) -> None:
        """Always succeeds from the caller's point of view: an unknown token is
        already not valid, and saying so would only help someone guessing."""
        token, client_id = form.get("token"), form.get("client_id")
        if not token:
            raise invalid_request("token is required.")
        self._repo.revoke_token(token, client_id=client_id or None, **caller.meta)

    # -- dynamic registration (RFC 7591), D3 --------------------------------
    def register(self, body: Any, caller: Caller) -> Optional[dict[str, Any]]:
        """None while the switch is off (the route answers 404)."""
        if not self._settings().dynamic_registration:
            return None
        if not isinstance(body, dict):
            raise OAuthError("invalid_client_metadata", "A JSON object is required.")
        redirects = body.get("redirect_uris")
        if not isinstance(redirects, list) or not 1 <= len(redirects) <= client_metadata.MAX_REDIRECT_URIS \
                or not all(uris.is_acceptable_redirect_uri(u) for u in redirects):
            raise OAuthError("invalid_redirect_uri", "redirect_uris must be https, or http on loopback.")
        grant_types = body.get("grant_types", [GRANT_AUTHORIZATION_CODE])
        if not isinstance(grant_types, list) or GRANT_AUTHORIZATION_CODE not in grant_types \
                or not set(grant_types) <= {GRANT_AUTHORIZATION_CODE, GRANT_REFRESH_TOKEN}:
            raise OAuthError("invalid_client_metadata", "grant_types must be authorization_code, "
                                                        "optionally with refresh_token.")
        response_types = body.get("response_types", ["code"])
        if response_types != ["code"]:
            raise OAuthError("invalid_client_metadata", "response_types must be [\"code\"].")
        name = client_metadata._text(body.get("client_name"), client_metadata.MAX_NAME) or "Unnamed application"
        client_uri = client_metadata._text(body.get("client_uri"), uris.MAX_URI)
        if client_uri is not None and not client_uri.startswith("https://"):
            client_uri = None
        application_type = body.get("application_type") if body.get("application_type") in ("native", "web") \
            else "web"
        client = self._repo.create_registered_client(
            kind=KIND_DYNAMIC, client_name=name, redirect_uris=redirects, client_uri=client_uri,
            metadata={"application_type": application_type, "grant_types": grant_types}, **caller.meta)
        response = {
            "client_id": client.client_id,
            "client_id_issued_at": int((client.created_at or self._now()).timestamp()),
            "client_name": name,
            "redirect_uris": list(redirects),
            "grant_types": grant_types,
            "response_types": ["code"],
            # Whatever was asked for: every client is public, and no secret is issued.
            "token_endpoint_auth_method": "none",
            "application_type": application_type,
        }
        if client_uri:
            response["client_uri"] = client_uri
        return response

    # -- helpers -----------------------------------------------------------
    def _require_enabled(self, credential: Optional[str]) -> OAuthSettings:
        """The settings, when sign-in is on for what this code or token was issued
        for. One we do not know goes on to be refused as invalid in the usual way."""
        settings = self._settings()
        kind = self._repo.resource_kind_of(credential) if settings.any_enabled else RESOURCE_MCP
        if kind is not None and not settings.allows(kind):
            # Not invalid_grant: a client must not throw its connection away
            # because an administrator paused the feature.
            raise OAuthError("temporarily_unavailable", _switched_off(kind), 503)
        return settings

    def _refused(self, endpoint: str, reason: str, caller: Caller, *, client: Optional[Client] = None,
                 grant_id: Optional[str] = None) -> None:
        details: dict[str, Any] = {"endpoint": endpoint, "reason": reason}
        if client is not None:
            details["oauth_client_id"] = client.id
        if grant_id is not None:
            details["grant_id"] = grant_id
        self._repo.audit(AuditEventType.OAUTH_REQUEST_REFUSED, details=details, **caller.meta)
