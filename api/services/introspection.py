"""Credential introspection service (CAT-197).

One function answers "is this credential active, and who is it?" for every
in-process consumer: the ``POST /auth/introspect`` route and the Python
Arrow Flight auth handler. It resolves credentials through the live
AuthMiddleware (``get_credential_resolver``), so introspection shares the
middleware's resolution caches: a credential introspected here and then used
on an ordinary request is resolved once, and both expire on the same TTL
(``AUTH_RESOLVED_CACHE_TTL``).

Fails closed: any error resolves to the inactive response.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from api.middleware.auth import _verify_identity_token, get_credential_resolver
from core.introspection import (
    TokenType,
    active_response,
    classify_credential,
    inactive_response,
    is_plausible_credential,
)

logger = logging.getLogger(__name__)


def _registered_module_actions() -> dict[str, tuple[str, ...]]:
    from core.module_registry import get_module_registry

    return {m.key: tuple(m.actions) for m in get_module_registry().list_modules()}


async def introspect_credential(credential: str) -> dict[str, Any]:
    """Introspect one credential (JWT, ``sk_live_`` or ``pk_live_``).

    Returns the contract response: the active shape, or exactly
    ``{"active": false}`` for anything inactive, whatever the reason.
    """
    if not is_plausible_credential(credential):
        return inactive_response()
    try:
        return await _introspect(credential)
    except Exception as e:  # fail closed; never echo error text (may hold DSNs)
        logger.error("Introspection failed closed: %s", type(e).__name__)
        return inactive_response()


async def _introspect(credential: str) -> dict[str, Any]:
    token_type = classify_credential(credential)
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


def introspect_credential_sync(credential: str) -> dict[str, Any]:
    """Blocking variant for threads without an event loop (Flight handlers).

    Must not be called from a thread that is running an event loop.
    """
    return asyncio.run(introspect_credential(credential))
