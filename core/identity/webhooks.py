"""Timing-safe HMAC-SHA256 webhook signature verification (CAT-196).

Catalyst's identity webhooks carry ``X-Webhook-Signature: <hex hmac-sha256 of
the raw body>``. Verification fails closed: no secret, no header, a malformed
header or a non-bytes body all return False. Secrets and signatures are never
logged.
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Mapping, Optional

WEBHOOK_SIGNATURE_HEADER = "X-Webhook-Signature"


def compute_hmac_signature(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _header(headers: Mapping[str, str], name: str) -> Optional[str]:
    """Case-insensitive lookup that works for plain dicts and Starlette Headers."""
    value = headers.get(name)
    if value is not None:
        return value
    wanted = name.lower()
    for key, candidate in headers.items():
        if isinstance(key, str) and key.lower() == wanted:
            return candidate
    return None


def verify_hmac_signature(
    secret: Optional[str],
    headers: Mapping[str, str],
    body: bytes,
    header_name: str = WEBHOOK_SIGNATURE_HEADER,
) -> bool:
    if not isinstance(secret, str) or not secret or not isinstance(body, (bytes, bytearray)):
        return False
    try:
        signature = _header(headers, header_name)
    except Exception:
        return False
    if not isinstance(signature, str) or not signature:
        return False
    expected = compute_hmac_signature(secret, bytes(body))
    try:
        provided = signature.encode("ascii")
    except UnicodeEncodeError:
        return False
    return hmac.compare_digest(provided, expected.encode("ascii"))
