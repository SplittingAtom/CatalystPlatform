"""Credential introspection service (CAT-197).

One function answers "is this credential active, and who is it?" for every
in-process consumer: the ``POST /auth/introspect`` route and the Python
Arrow Flight auth handler. It resolves credentials through the live
AuthMiddleware (``get_credential_resolver``), so introspection shares the
middleware's resolution caches: a credential introspected here and then used
on an ordinary request is resolved once, and both expire on the same TTL
(``AUTH_RESOLVED_CACHE_TTL``).

MCP sign-in access tokens (CAT-357) take their own path and are never cached
here; see ``_introspect_mcp_oauth``.

Fails closed: any error resolves to the inactive response.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
from typing import Any, Optional

from api.middleware.auth import _verify_identity_token, get_credential_resolver
from core.introspection import (
    TokenType,
    active_response,
    classify_credential,
    inactive_response,
    is_plausible_credential,
    is_unintrospectable_oauth_value,
    mcp_oauth_response,
)
from core.oauth import tokens as oauth_tokens
from core.oauth.principal import narrow_to_scope

logger = logging.getLogger(__name__)


def _registered_module_actions() -> dict[str, tuple[str, ...]]:
    from core.module_registry import get_module_registry

    return {m.key: tuple(m.actions) for m in get_module_registry().list_modules()}


async def introspect_credential(credential: str, resource: Optional[str] = None) -> dict[str, Any]:
    """Introspect one credential (JWT, ``sk_live_``, ``pk_live_`` or an MCP
    sign-in access token).

    ``resource`` is the address of the server asking, as it is registered. It
    matters only for sign-in tokens, which are active for the one server they
    were issued for and for nobody else (see ``_introspect_mcp_oauth``).

    Returns the contract response: the active shape, or exactly
    ``{"active": false}`` for anything inactive, whatever the reason.
    """
    if not is_plausible_credential(credential):
        return inactive_response()
    try:
        return await _introspect(credential, resource)
    except Exception as e:  # fail closed; never echo error text (may hold DSNs)
        logger.error("Introspection failed closed: %s", type(e).__name__)
        return inactive_response()


async def _introspect(credential: str, resource: Optional[str] = None) -> dict[str, Any]:
    if is_unintrospectable_oauth_value(credential):
        return inactive_response()
    token_type = classify_credential(credential)
    if token_type is TokenType.MCP_OAUTH:
        return await asyncio.to_thread(_introspect_mcp_oauth, credential, resource)
    exp = None
    if token_type is TokenType.JWT:
        # Signature + expiry first (cheap, local); also gives us `exp`.
        loop = asyncio.get_running_loop()
        identity = await loop.run_in_executor(None, _verify_identity_token, credential)
        if not identity.active:
            return inactive_response()
        exp = identity.expires_at

    user = await get_credential_resolver().resolve_credential(credential)
    if user is None:
        return inactive_response()
    return active_response(user, token_type, _registered_module_actions(), exp=exp)


def _oauth_repository():
    from config.settings import get_app_db_uri
    from core.oauth.repository import OAuthRepository

    uri = get_app_db_uri()
    return OAuthRepository(uri) if uri else None


def _restricted_user(user_id: str):
    """The person as a personal key would see them: never super admin, never
    user management. None when they do not exist or are deactivated."""
    from config.settings import get_app_db_uri
    from core.user_api_keys_repository import UserApiKeysRepository

    return UserApiKeysRepository(get_app_db_uri()).restricted_user_context(user_id)


def _sign_in_enabled() -> bool:
    from core.oauth.settings import get_settings

    return get_settings().enabled


def _introspect_mcp_oauth(token: str, resource: Optional[str]) -> dict[str, Any]:
    """An MCP sign-in access token (CAT-357). Blocking; runs in a thread.

    Active only when the caller names, exactly, the server the token was
    issued for. A service that does not say which server it is (the REST API,
    compute, Flight, an MCP server built before sign-in) therefore sees every
    sign-in token as inactive, whatever version it runs: a token cannot be
    presented anywhere but at its own audience (decision D2).

    Nothing is cached here. The token, its grant, the client and the person
    are read on every call, so a revocation is seen on the next introspection;
    the only delay left is the caller's own cache.
    """
    if not resource or not _sign_in_enabled():
        return inactive_response()
    repository = _oauth_repository()
    if repository is None:
        return inactive_response()
    info = repository.resolve_token(token, oauth_tokens.ACCESS)
    if info is None or not hmac.compare_digest(info.resource.encode(), resource.encode()):
        return inactive_response()
    registered = repository.get_resource(info.resource)
    if registered is None or not registered.enabled:
        return inactive_response()
    person = _restricted_user(info.user_id)
    if person is None:
        return inactive_response()
    return mcp_oauth_response(
        narrow_to_scope(person, info.scope), _registered_module_actions(),
        exp=int(info.expires_at.timestamp()), aud=info.resource, client_id=info.client_id,
        oauth_scope=info.scope)


def introspect_credential_sync(credential: str) -> dict[str, Any]:
    """Blocking variant for threads without an event loop (Flight handlers).

    Must not be called from a thread that is running an event loop.
    """
    return asyncio.run(introspect_credential(credential))
