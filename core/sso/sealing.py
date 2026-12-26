"""Fernet sealing (``SSO_ENCRYPTION_KEY``): state cookie, one-time payloads, client secrets."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any, Mapping, Optional

from cryptography.fernet import Fernet, InvalidToken

from core.sso.errors import SsoConfigError

ENCRYPTION_KEY_MISSING = "encryption_key_missing"


class Sealer:
    """Authenticated encryption with a TTL check on open. Raises on a bad key."""

    def __init__(self, key: str) -> None:
        self._fernet = Fernet(key.encode() if isinstance(key, str) else key)

    def seal(self, payload: Mapping[str, Any]) -> str:
        data = json.dumps(dict(payload), separators=(",", ":"), sort_keys=True).encode()
        return self._fernet.encrypt(data).decode()

    def open(self, token: str, ttl_seconds: Optional[int] = None) -> Optional[dict[str, Any]]:
        """The payload, or None when tampered, foreign, expired or malformed."""
        if not isinstance(token, str) or not token:
            return None
        try:
            raw = self._fernet.decrypt(token.encode(), ttl=ttl_seconds)
            payload = json.loads(raw)
        except (InvalidToken, ValueError, TypeError):
            return None
        return payload if isinstance(payload, dict) else None

    def encrypt_secret(self, secret: str) -> str:
        return self._fernet.encrypt(secret.encode()).decode()

    def decrypt_secret(self, token: str) -> Optional[str]:
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except (InvalidToken, ValueError, TypeError):
            return None


def sealer_from_key(key: Optional[str]) -> Sealer:
    """A Sealer, or ``SsoConfigError(encryption_key_missing)`` (409) when unset/invalid."""
    if not key:
        raise SsoConfigError(ENCRYPTION_KEY_MISSING,
                             "Set SSO_ENCRYPTION_KEY (a Fernet key) on the API first.", 409)
    try:
        return Sealer(key)
    except (ValueError, TypeError):
        raise SsoConfigError(ENCRYPTION_KEY_MISSING,
                             "SSO_ENCRYPTION_KEY is not a valid Fernet key.", 409) from None


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def state_for_cookie(sealed_cookie: str) -> str:
    """``state`` = base64url(sha256(sealed cookie)): binds the request to the browser."""
    return b64url(hashlib.sha256(sealed_cookie.encode()).digest())


def constant_time_equal(a: object, b: object) -> bool:
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    return hmac.compare_digest(a.encode(), b.encode())


def pkce_challenge(verifier: str) -> str:
    return b64url(hashlib.sha256(verifier.encode()).digest())
