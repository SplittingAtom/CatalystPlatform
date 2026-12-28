"""POST /auth/introspect: RFC 7662-shaped token introspection (CAT-197).

The language-neutral way to validate a Catalyst credential (JWT, ``sk_live_``
or ``pk_live_``) and resolve its principal and effective permissions.
Contract: ``docs/external-integration/auth-introspection.md``.

Caller policy (contract §3):

* **Self-introspection.** The credential is its own authentication. Send it
  in a header (``Authorization: Bearer …`` or ``X-API-Key``) or as the RFC
  7662 ``token`` parameter (JSON or form body), not both unless they match.
* **Third-party introspection.** A header credential *different* from the
  ``token`` parameter is the caller. It must be active and hold
  ``user_management:read``; otherwise 401 ``invalid_client`` / 403
  ``insufficient_scope``. The subject token's state is never revealed to an
  unauthorized caller.

MCP sign-in access tokens (``mcp_oauth``, CAT-357) are active only for a
caller that sends ``resource``, the address of the MCP server asking, equal to
the token's audience. Everyone else gets ``{"active": false}`` for them.

The endpoint is public in the auth middleware: it authenticates the caller
itself so an inactive credential gets ``200 {"active": false}``, never a 401.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
from typing import Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from api.middleware.auth import extract_api_key, get_credential_resolver
from api.middleware.rate_limit import SlidingWindowRateLimiter
from api.routes.auth import _get_client_ip
from api.services.introspection import introspect_credential
from core.introspection import is_plausible_credential
from core.permissions import authorize

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Authentication"])

THIRD_PARTY_PERMISSION = "user_management:read"
MAX_BODY_BYTES = 16 * 1024
_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}

# Per-client-IP budget, built like the login limiter (Valkey when available,
# in-memory otherwise). Generous, because services such as the Flight servers
# introspect on every cache miss on behalf of their users. There is
# deliberately no stricter "failed attempts" budget: credentials are
# high-entropy, so it would not slow guessing, and a budget that throttles an
# IP after N inactive results lets anyone who shares (or spoofs) that IP lock
# out its valid users (CAT-197 security review).
_RATE_PER_MINUTE = int(os.getenv("INTROSPECT_RATE_LIMIT_PER_MINUTE", "600"))
_RATE_PER_HOUR = int(os.getenv("INTROSPECT_RATE_LIMIT_PER_HOUR", "20000"))

_introspect_rate_limiter = None


def _make_limiter(per_minute: int, per_hour: int):
    try:
        from config.settings import get_valkey_config

        cfg = get_valkey_config()
        if cfg.enabled and cfg.rate_limit_enabled:
            from api.middleware.rate_limit import ValkeyRateLimiter
            from core.valkey_client import get_valkey_client

            if get_valkey_client().is_available():
                return ValkeyRateLimiter(requests_per_minute=per_minute, requests_per_hour=per_hour)
    except Exception as e:
        logger.warning("Introspection rate limiter falling back to memory: %s", type(e).__name__)
    return SlidingWindowRateLimiter(requests_per_minute=per_minute, requests_per_hour=per_hour)


def _rate_limiter():
    global _introspect_rate_limiter
    if _introspect_rate_limiter is None:
        _introspect_rate_limiter = _make_limiter(_RATE_PER_MINUTE, _RATE_PER_HOUR)
    return _introspect_rate_limiter


def _error(status: int, error: str, headers: Optional[dict] = None) -> JSONResponse:
    return JSONResponse({"error": error}, status_code=status, headers={**_NO_STORE, **(headers or {})})


def _throttled(ip: str) -> Optional[JSONResponse]:
    """429 if this IP is over its budget; consumes one request."""
    allowed, retry_after = _rate_limiter().is_allowed(f"introspect:ip:{ip}")
    if not allowed:
        return _error(429, "rate_limited", {"Retry-After": str(retry_after or 60)})
    return None


def _header_credential(request: Request) -> Optional[str]:
    """The credential in the request headers (never cookies or query params)."""
    api_key = extract_api_key(request)
    if api_key:
        return api_key
    auth = request.headers.get("Authorization", "")
    return auth[7:] if auth.startswith("Bearer ") and len(auth) > 7 else None


class _BadRequest(Exception):
    pass


async def _bounded_body(request: Request) -> bytes:
    """Read the body, refusing anything over MAX_BODY_BYTES without buffering it."""
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > MAX_BODY_BYTES):
        raise _BadRequest()
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise _BadRequest()
        chunks.append(chunk)
    body = b"".join(chunks)
    request._body = body  # let request.form() re-read it  # noqa: SLF001
    return body


MAX_RESOURCE_LENGTH = 2048


async def _body_params(request: Request) -> tuple[Optional[str], Optional[str]]:
    """The RFC 7662 ``token`` parameter and the ``resource`` parameter (the
    address of the server asking; MCP sign-in tokens only) from a JSON or form
    body. Either may be absent."""
    raw = await _bounded_body(request)
    if not raw:
        return None, None
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type == "application/json":
        try:
            payload = json.loads(raw)
        except ValueError:
            raise _BadRequest()
        token = payload.get("token") if isinstance(payload, dict) else None
        resource = payload.get("resource") if isinstance(payload, dict) else None
    elif content_type == "application/x-www-form-urlencoded":
        form = await request.form()
        token, resource = form.get("token"), form.get("resource")
    else:
        raise _BadRequest()
    if token is not None and (not isinstance(token, str) or not token):
        raise _BadRequest()
    if resource is not None and (not isinstance(resource, str) or not resource
                                 or len(resource) > MAX_RESOURCE_LENGTH):
        raise _BadRequest()
    return token, resource


async def _caller_may_introspect_others(credential: str) -> Optional[bool]:
    """True/False for an active caller, None when the caller is not active."""
    if not is_plausible_credential(credential):
        return None
    try:
        caller = await get_credential_resolver().resolve_credential(credential)
    except Exception as e:
        logger.error("Introspection caller resolution failed closed: %s", type(e).__name__)
        return None
    if caller is None:
        return None
    return authorize(caller, THIRD_PARTY_PERMISSION)


@router.post("/introspect")
async def introspect(request: Request) -> JSONResponse:
    """Introspect a credential (RFC 7662 shape). See the module docstring."""
    ip = _get_client_ip(request)
    throttled = _throttled(ip)
    if throttled is not None:
        return throttled

    try:
        subject, resource = await _body_params(request)
    except _BadRequest:
        return _error(400, "invalid_request")
    header = _header_credential(request)
    if subject is None and header is None:
        return _error(400, "invalid_request")

    if subject is not None and header is not None and not hmac.compare_digest(
        subject.encode("utf-8"), header.encode("utf-8")
    ):
        allowed = await _caller_may_introspect_others(header)
        if allowed is None:
            return _error(401, "invalid_client")
        if not allowed:
            return _error(403, "insufficient_scope")

    result = await introspect_credential(subject if subject is not None else header, resource)
    return JSONResponse(result, headers=_NO_STORE)
