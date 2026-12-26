"""Single-use tokens in Valkey: exchange codes, link tokens, spent states.

Keys are ``sso:<kind>:<sha256(token)>`` (the raw token is never a key) and
payloads are Fernet-sealed, so GoTrue tokens are not plaintext in Valkey.
``take`` is GETDEL: a token works once. Without Valkey the store refuses
(multi-replica API) unless Valkey is disabled in config (local dev), where an
in-process dict is used.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import threading
import time
from typing import Any, Callable, Optional, Protocol

from core.sso.errors import SsoFlowError
from core.sso.sealing import Sealer

logger = logging.getLogger(__name__)


class KeyValue(Protocol):
    def set(self, key: str, value: str, ttl: int, nx: bool = False) -> bool: ...
    def take(self, key: str) -> Optional[str]: ...
    def get(self, key: str) -> Optional[str]: ...


class MemoryKeyValue:
    """In-process fallback (single replica / tests)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._data: dict[str, tuple[float, str]] = {}
        self._lock = threading.Lock()
        self._clock = clock

    def _live(self, key: str) -> Optional[str]:
        entry = self._data.get(key)
        if entry is None:
            return None
        if entry[0] <= self._clock():
            self._data.pop(key, None)
            return None
        return entry[1]

    def set(self, key: str, value: str, ttl: int, nx: bool = False) -> bool:
        with self._lock:
            if nx and self._live(key) is not None:
                return False
            self._data[key] = (self._clock() + ttl, value)
            return True

    def take(self, key: str) -> Optional[str]:
        with self._lock:
            value = self._live(key)
            self._data.pop(key, None)
            return value

    def get(self, key: str) -> Optional[str]:
        with self._lock:
            return self._live(key)


class ValkeyKeyValue:
    def __init__(self, client: Any) -> None:
        self._client = client  # redis.Redis

    def set(self, key: str, value: str, ttl: int, nx: bool = False) -> bool:
        return bool(self._client.set(key, value, ex=ttl, nx=nx))

    def take(self, key: str) -> Optional[str]:
        return self._decode(self._client.getdel(key))

    def get(self, key: str) -> Optional[str]:
        return self._decode(self._client.get(key))

    @staticmethod
    def _decode(value: Any) -> Optional[str]:
        return value.decode() if isinstance(value, bytes) else value


_memory_fallback = MemoryKeyValue()


def default_key_value() -> KeyValue:
    try:
        from config.settings import get_valkey_config
        from core.valkey_client import get_valkey_client

        if not get_valkey_config().enabled:
            return _memory_fallback
        client = get_valkey_client()
        if client.is_available() and client.client is not None:
            return ValkeyKeyValue(client.client)
    except Exception as exc:
        logger.error("Valkey unavailable for SSO one-time tokens: %s", type(exc).__name__)
    raise SsoFlowError("provider_unavailable")


def _key(kind: str, token: str) -> str:
    return f"sso:{kind}:{hashlib.sha256(token.encode()).hexdigest()}"


class OneTimeStore:
    def __init__(self, sealer: Sealer, kv: KeyValue) -> None:
        self._sealer = sealer
        self._kv = kv

    def put(self, kind: str, payload: dict[str, Any], ttl_seconds: int) -> str:
        token = secrets.token_urlsafe(32)
        self._kv.set(_key(kind, token), self._sealer.seal(payload), ttl_seconds)
        return token

    def take(self, kind: str, token: object, ttl_seconds: int) -> Optional[dict[str, Any]]:
        if not isinstance(token, str) or not token or len(token) > 256:
            return None
        sealed = self._kv.take(_key(kind, token))
        return self._sealer.open(sealed, ttl_seconds) if sealed else None

    def peek(self, kind: str, token: object, ttl_seconds: int) -> Optional[dict[str, Any]]:
        """Read without consuming (link-intent banner)."""
        if not isinstance(token, str) or not token or len(token) > 256:
            return None
        sealed = self._kv.get(_key(kind, token))
        return self._sealer.open(sealed, ttl_seconds) if sealed else None

    def discard(self, kind: str, token: object) -> None:
        if isinstance(token, str) and token and len(token) <= 256:
            self._kv.take(_key(kind, token))

    def spend(self, kind: str, token: str, ttl_seconds: int) -> bool:
        """True the first time ``token`` is spent; False on a replay."""
        return self._kv.set(_key(kind, token), "1", ttl_seconds, nx=True)
