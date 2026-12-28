"""Fetching a client's metadata document (Client ID Metadata Documents).

The address is chosen by an untrusted party, so this is an outbound request
under the existing rules in ``core/compute/mcp_ssrf.py``: https only, no
userinfo, no internal names, no loopback / private / link-local / metadata
address whether literal or behind DNS. On top of those:

* only globally routable addresses are accepted (the shared rule lets the
  shared address space 100.64.0.0/10 through);
* the name is resolved once, every address is checked, and the connection goes
  to the address that was checked (the hostname is still used for TLS), so a
  second DNS answer cannot redirect the request;
* redirects are never followed;
* 5 seconds, 5 KiB (the draft's recommendation), JSON only;
* nothing but a valid document is ever cached (the caller stores it).

An operator may exempt name patterns from the private-range rule with
``OAUTH_CLIENT_METADATA_ALLOWED_HOSTS`` (lab clusters publish their own
clients, Kaiju for one, on RFC 1918 ingress addresses). Loopback and the
metadata endpoints stay blocked for those too.
"""

from __future__ import annotations

import asyncio
import fnmatch
import ipaddress
import json
import logging
import re
import socket
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional
from urllib.parse import urlsplit

import httpx

from core.compute.mcp_ssrf import SsrfError, validate_mcp_url
from core.oauth import uris
from core.oauth.settings import Deployment

logger = logging.getLogger(__name__)

MAX_BYTES = 5 * 1024
TIMEOUT_SECONDS = 5.0
MIN_CACHE_SECONDS = 300
DEFAULT_CACHE_SECONDS = 3600
MAX_CACHE_SECONDS = 86400
MAX_REDIRECT_URIS = 20
MAX_NAME = 200
_MAX_AGE = re.compile(r"(?:^|,)\s*max-age\s*=\s*\"?(\d{1,9})\"?\s*(?:,|$)", re.IGNORECASE)
_NO_STORE = re.compile(r"(?:^|,)\s*(?:no-store|no-cache)\s*(?:,|=|$)", re.IGNORECASE)

Resolver = Callable[..., Any]


class MetadataError(Exception):
    """code: invalid_client_id | blocked_address | unreachable | bad_status |
    too_large | not_json | invalid_document | client_id_mismatch |
    unsupported_auth_method | invalid_redirect_uris"""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ClientDocument:
    client_id: str
    client_name: str
    client_uri: Optional[str]
    redirect_uris: tuple[str, ...]
    document: Mapping[str, Any]   # the validated properties we keep
    cache_seconds: int


def origin_of(url: str) -> str:
    try:
        parts = urlsplit(url)
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        return ""
    return f"{parts.scheme}://{(parts.hostname or '').lower()}{port}"


def is_test_insecure(client_id: object, deployment: Deployment) -> bool:
    """A document on an origin listed in OAUTH_TEST_INSECURE_CLIENT_ORIGINS (test stacks)."""
    if not deployment.test_insecure_origins or not isinstance(client_id, str):
        return False
    if len(client_id) > uris.MAX_URI or "#" in client_id or "?" in client_id or "@" in client_id:
        return False
    return origin_of(client_id) in deployment.test_insecure_origins and urlsplit(client_id).path not in ("", "/")


def is_document_client_id(client_id: object, deployment: Deployment) -> bool:
    return uris.is_metadata_document_client_id(client_id) or is_test_insecure(client_id, deployment)


def cache_seconds(cache_control: Optional[str]) -> int:
    """HTTP cache headers, within our own bounds (draft section 4.4)."""
    if not cache_control:
        return DEFAULT_CACHE_SECONDS
    if _NO_STORE.search(cache_control):
        return MIN_CACHE_SECONDS
    match = _MAX_AGE.search(cache_control)
    if not match:
        return DEFAULT_CACHE_SECONDS
    return min(max(int(match.group(1)), MIN_CACHE_SECONDS), MAX_CACHE_SECONDS)


def _text(value: Any, limit: int) -> Optional[str]:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or len(value) > limit or any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in value):
        return None
    return value


def validate_document(client_id: str, document: Any, cache_control: Optional[str] = None) -> ClientDocument:
    if not isinstance(document, dict):
        raise MetadataError("invalid_document")
    if document.get("client_id") != client_id:  # simple string comparison, RFC 3986 section 6.2.1
        raise MetadataError("client_id_mismatch")
    if "client_secret" in document or "client_secret_expires_at" in document:
        raise MetadataError("invalid_document")
    method = document.get("token_endpoint_auth_method", "none")
    if method != "none":
        # Shared secrets are forbidden for these clients; key-based client
        # authentication is not offered. Only public clients with PKCE.
        raise MetadataError("unsupported_auth_method")
    name = _text(document.get("client_name"), MAX_NAME)
    if name is None:
        raise MetadataError("invalid_document")
    redirects = document.get("redirect_uris")
    if not isinstance(redirects, list) or not 1 <= len(redirects) <= MAX_REDIRECT_URIS:
        raise MetadataError("invalid_redirect_uris")
    if not all(uris.is_acceptable_redirect_uri(u) for u in redirects):
        raise MetadataError("invalid_redirect_uris")
    grant_types = document.get("grant_types", ["authorization_code"])
    response_types = document.get("response_types", ["code"])
    if not isinstance(grant_types, list) or "authorization_code" not in grant_types:
        raise MetadataError("invalid_document")
    if not isinstance(response_types, list) or "code" not in response_types:
        raise MetadataError("invalid_document")
    client_uri = _text(document.get("client_uri"), uris.MAX_URI)
    if client_uri is not None and not client_uri.startswith("https://"):
        client_uri = None
    kept = {"client_name": name, "redirect_uris": list(redirects),
            "grant_types": [g for g in grant_types if isinstance(g, str)][:8]}
    if client_uri:
        kept["client_uri"] = client_uri
    application_type = _text(document.get("application_type"), 20)
    if application_type in ("native", "web"):
        kept["application_type"] = application_type
    return ClientDocument(client_id=client_id, client_name=name, client_uri=client_uri,
                          redirect_uris=tuple(redirects), document=kept,
                          cache_seconds=cache_seconds(cache_control))


async def _resolve(host: str, port: int, resolve: Resolver) -> list[tuple]:
    loop = asyncio.get_running_loop()
    try:
        return list(await loop.run_in_executor(
            None, lambda: resolve(host, port, type=socket.SOCK_STREAM)))
    except (OSError, ValueError):
        raise MetadataError("unreachable") from None


async def _pinned_target(client_id: str, deployment: Deployment, resolve: Resolver) -> tuple[str, dict, dict]:
    """(url to request, headers, extensions): the checked address, the real name for TLS."""
    parts = urlsplit(client_id)
    host = (parts.hostname or "").lower()
    port = parts.port or 443
    infos = await _resolve(host, port, resolve)
    try:
        validate_mcp_url(client_id, resolve=lambda *_a, **_k: infos, allowed_hosts=deployment.allowed_hosts)
    except SsrfError:
        raise MetadataError("blocked_address") from None
    addresses = [str(i[4][0]).split("%", 1)[0] for i in infos if len(i) > 4 and i[4]]
    if not addresses:
        raise MetadataError("unreachable")
    if not any(fnmatch.fnmatchcase(host, pattern) for pattern in deployment.allowed_hosts):
        # Stricter than the shared rule: anything that is not a globally routable
        # address is refused, which also covers the shared address space
        # 100.64.0.0/10 (carrier NAT, some clouds' metadata services).
        for candidate in addresses:
            try:
                if not ipaddress.ip_address(candidate).is_global:
                    raise MetadataError("blocked_address")
            except ValueError:
                raise MetadataError("blocked_address") from None
    address = addresses[0]
    literal = f"[{address}]" if ":" in address else address
    path = parts.path or "/"
    host_header = host if port == 443 else f"{host}:{port}"
    return f"https://{literal}:{port}{path}", {"Host": host_header}, {"sni_hostname": host}


async def fetch_client_document(client_id: str, deployment: Deployment, *,
                                resolve: Resolver = socket.getaddrinfo,
                                transport: Optional[httpx.AsyncBaseTransport] = None) -> ClientDocument:
    """Fetch and validate. Raises :class:`MetadataError`; never returns a partial document."""
    if is_test_insecure(client_id, deployment):
        url, headers, extensions = client_id, {}, {}
    elif uris.is_metadata_document_client_id(client_id):
        url, headers, extensions = await _pinned_target(client_id, deployment, resolve)
    else:
        raise MetadataError("invalid_client_id")
    headers = {**headers, "Accept": "application/json", "User-Agent": "catalyst-oauth/1"}
    body = bytearray()
    try:
        async with httpx.AsyncClient(follow_redirects=False, timeout=TIMEOUT_SECONDS, trust_env=False,
                                     transport=transport) as http:
            async with http.stream("GET", url, headers=headers, extensions=extensions) as response:
                if response.status_code != 200:  # includes every redirect
                    raise MetadataError("bad_status")
                if "json" not in response.headers.get("content-type", "").lower():
                    raise MetadataError("not_json")
                cache_control = response.headers.get("cache-control")
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_BYTES:
                        raise MetadataError("too_large")
    except httpx.HTTPError as exc:
        logger.info("client metadata fetch failed: %s", type(exc).__name__)
        raise MetadataError("unreachable") from None
    try:
        document = json.loads(bytes(body))
    except (ValueError, UnicodeDecodeError):
        raise MetadataError("not_json") from None
    return validate_document(client_id, document, cache_control)
