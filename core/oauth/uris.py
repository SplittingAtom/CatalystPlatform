"""Client ids, redirect addresses, resources and scopes: parsing and comparison.

Everything a client sends is compared as an exact string, with one exception
that the standards require: a loopback redirect address may use any port
(RFC 8252 section 7.3), because a native client listens on whichever port is
free.
"""

from __future__ import annotations

import re
from typing import Iterable, Optional, Sequence
from urllib.parse import urlsplit

MAX_URI = 2048
MAX_STATE = 4096
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_SCOPE_TOKEN = re.compile(r"^[\x21\x23-\x5b\x5d-\x7e]+$")  # RFC 6749 scope-token
_CHALLENGE = re.compile(r"^[A-Za-z0-9\-._~]{43,128}$")     # RFC 7636, S256 gives exactly 43
_VERIFIER = re.compile(r"^[A-Za-z0-9\-._~]{43,128}$")


def _clean(raw: object) -> Optional[str]:
    if not isinstance(raw, str) or not raw or len(raw) > MAX_URI:
        return None
    if any(ord(ch) <= 0x20 or ch == "\x7f" or ch == "\\" for ch in raw):
        return None
    return raw


def is_metadata_document_client_id(client_id: object) -> bool:
    """A client id that is the https address of a metadata document
    (draft-ietf-oauth-client-id-metadata-document section 3): https, a path,
    no dot segments, no fragment, no userinfo. A query string is discouraged
    there; it is refused here so one document has one address."""
    raw = _clean(client_id)
    if raw is None or not raw.startswith("https://"):
        return False
    try:
        parts = urlsplit(raw)
        _ = parts.port
    except ValueError:
        return False
    if not parts.hostname or parts.username is not None or parts.password is not None:
        return False
    if parts.fragment or "#" in raw or parts.query or "?" in raw:
        return False
    if parts.path in ("", "/"):
        return False
    return not any(segment in (".", "..") for segment in parts.path.split("/"))


def looks_like_url(client_id: object) -> bool:
    return isinstance(client_id, str) and "://" in client_id


def is_loopback_redirect(uri: str) -> bool:
    try:
        parts = urlsplit(uri)
    except ValueError:
        return False
    return parts.scheme == "http" and (parts.hostname or "") in LOOPBACK_HOSTS


def is_acceptable_redirect_uri(uri: object) -> bool:
    """What a client may register: https anywhere, or http on loopback (MCP
    authorization, "Communication Security"). No fragment, no userinfo."""
    raw = _clean(uri)
    if raw is None:
        return False
    try:
        parts = urlsplit(raw)
        _ = parts.port
    except ValueError:
        return False
    if not parts.hostname or parts.username is not None or parts.password is not None:
        return False
    if parts.fragment or "#" in raw:
        return False
    if parts.scheme == "https":
        return True
    return parts.scheme == "http" and parts.hostname in LOOPBACK_HOSTS


def redirect_uri_matches(requested: str, registered: Sequence[str]) -> bool:
    """Exact string match; for a registered loopback address, any port."""
    if requested in registered:
        return True
    if not is_loopback_redirect(requested):
        return False
    try:
        want = urlsplit(requested)
        _ = want.port
    except ValueError:
        return False
    for candidate in registered:
        if not is_loopback_redirect(candidate):
            continue
        have = urlsplit(candidate)
        if (have.hostname, have.path, have.query) == (want.hostname, want.path, want.query):
            return True
    return False


def redirect_host(uri: str) -> str:
    """The host a person is sent back to, for the consent page."""
    parts = urlsplit(uri)
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    return f"{host}:{parts.port}" if parts.port else host


def is_valid_resource(resource: object) -> bool:
    """RFC 8707 section 2: an absolute URI without a fragment."""
    raw = _clean(resource)
    if raw is None or "#" in raw:
        return False
    try:
        parts = urlsplit(raw)
    except ValueError:
        return False
    return parts.scheme in ("https", "http") and bool(parts.hostname)


def parse_scope(raw: object) -> Optional[tuple[str, ...]]:
    """Space-delimited scope -> sorted unique tokens. None when malformed;
    an absent or empty parameter gives ()."""
    if raw is None or raw == "":
        return ()
    if not isinstance(raw, str) or len(raw) > 1024:
        return None
    tokens = raw.split(" ")
    if any(not _SCOPE_TOKEN.match(token) for token in tokens):
        return None
    return tuple(sorted(set(tokens)))


def format_scope(scope: Iterable[str]) -> str:
    return " ".join(sorted(set(scope)))


def is_code_challenge(value: object) -> bool:
    return isinstance(value, str) and bool(_CHALLENGE.match(value))


def is_code_verifier(value: object) -> bool:
    return isinstance(value, str) and bool(_VERIFIER.match(value))
