"""Where an SSO sign-in lands afterwards (spec §5.2; port of Kobe return-to.ts).

Either a relative path on the Catalyst UI origin (never ``//`` or ``/\\``) or an
absolute https URL whose host is in ``SSO_RETURN_HOSTS`` (http only for
``localhost`` when the deployment is not secure). Anything else becomes ``/``.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from core.sso.config import SsoConfig

RETURN_TO_MAX = 2048
_ENCODED_SLASHES = re.compile(r"%2f|%5c", re.IGNORECASE)


def _has_control_or_backslash(raw: str) -> bool:
    return any(ord(ch) < 0x20 or ch == "\x7f" or ch == "\\" for ch in raw)


def _safe_relative(raw: str) -> str:
    if raw.startswith("//") or raw.startswith("/\\"):
        return "/"
    if _ENCODED_SLASHES.search(raw):
        return "/"
    parts = urlsplit(raw)
    if parts.scheme or parts.netloc:
        return "/"
    return raw


def _safe_absolute(raw: str, config: SsoConfig) -> str:
    try:
        parts = urlsplit(raw)
        host = (parts.hostname or "").lower()
        _ = parts.port  # raises ValueError on a garbled port
    except ValueError:
        return "/"
    if parts.username is not None or parts.password is not None or not host:
        return "/"
    if host not in config.return_hosts:
        return "/"
    if parts.scheme == "https":
        return raw
    if parts.scheme == "http" and host == "localhost" and not config.secure:
        return raw
    return "/"


def safe_return_to(raw: object, config: SsoConfig) -> str:
    if not isinstance(raw, str) or not raw or len(raw) > RETURN_TO_MAX:
        return "/"
    if _has_control_or_backslash(raw):
        return "/"
    if raw.startswith("/"):
        return _safe_relative(raw)
    return _safe_absolute(raw, config)
