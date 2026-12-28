"""Authorization requests waiting for the person to sign in and decide.

``/oauth/authorize`` validates a request, stores it here and sends the browser
to the consent page with only an opaque id. The id is the only thing that
crosses the login round trip, so the request cannot be altered on the way:
PKCE challenge, state, redirect address, resource and scope stay server-side.

Stored in Valkey for ten minutes under ``oauth:authz:<sha256(id)>`` (the id
itself is never a key). ``take`` is GETDEL: a request is decided once. Nothing
stored is a credential: the PKCE challenge is public by design and ``state``
is the client's own opaque value.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from typing import Any, Optional

from core.oauth.settings import PENDING_REQUEST_TTL_SECONDS
from core.sso.one_time import KeyValue

_ID_LENGTH = 43  # secrets.token_urlsafe(32)


def _key(request_id: str) -> str:
    return "oauth:authz:" + hashlib.sha256(request_id.encode()).hexdigest()


def _well_formed(request_id: object) -> bool:
    return isinstance(request_id, str) and len(request_id) == _ID_LENGTH and \
        all(ch.isalnum() or ch in "-_" for ch in request_id)


class PendingStore:
    def __init__(self, kv: KeyValue, ttl_seconds: int = PENDING_REQUEST_TTL_SECONDS) -> None:
        self._kv, self._ttl = kv, ttl_seconds

    def put(self, payload: dict[str, Any]) -> str:
        request_id = secrets.token_urlsafe(32)
        self._kv.set(_key(request_id), json.dumps(payload, separators=(",", ":")), self._ttl)
        return request_id

    def peek(self, request_id: object) -> Optional[dict[str, Any]]:
        return self._load(self._kv.get(_key(request_id))) if _well_formed(request_id) else None  # type: ignore[arg-type]

    def take(self, request_id: object) -> Optional[dict[str, Any]]:
        return self._load(self._kv.take(_key(request_id))) if _well_formed(request_id) else None  # type: ignore[arg-type]

    @staticmethod
    def _load(raw: Optional[str]) -> Optional[dict[str, Any]]:
        if not raw:
            return None
        try:
            payload = json.loads(raw)
        except ValueError:
            return None
        return payload if isinstance(payload, dict) else None
