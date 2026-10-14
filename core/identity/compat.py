"""Fail-closed token validation that also accepts pre-CAT-196 clients.

Before CAT-196 the auth middleware validated JWTs with
``get_supabase_client().validate_token_sync(token) -> dict | None``. Existing
tests (and ``services/models`` test fixtures) still patch that seam with
objects that only have ``validate_token_sync``. ``validate_token_with`` accepts
either a real ``IdentityProvider`` or such a legacy client and always returns
a neutral ``TokenValidation``. It never raises. Deprecated: new code should
pass an ``IdentityProvider``.
"""

from __future__ import annotations

import logging
from typing import Any

from core.identity.provider import IdentityProvider
from core.identity.types import TokenValidation

logger = logging.getLogger(__name__)


def _validate_legacy(client: Any, token: str) -> TokenValidation:
    from core.identity.supabase_provider import validation_from_gotrue_claims

    validator = getattr(client, "validate_token_sync", None)
    if not callable(validator):
        logger.error("Identity provider object has no token validator; rejecting token")
        return TokenValidation.invalid()
    return validation_from_gotrue_claims(validator(token))


def validate_token_with(provider: Any, token: str) -> TokenValidation:
    try:
        if isinstance(provider, IdentityProvider):
            result = provider.validate_token(token)
        else:
            result = _validate_legacy(provider, token)
    except Exception as e:
        logger.error("Identity provider raised during token validation: %s", type(e).__name__)
        return TokenValidation.invalid()
    if not isinstance(result, TokenValidation):
        logger.error("Identity provider returned %s, not TokenValidation", type(result).__name__)
        return TokenValidation.invalid()
    return result
