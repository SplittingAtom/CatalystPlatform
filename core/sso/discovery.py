"""OIDC discovery and JWKS, cached (spec §5.1).

Discovery must report exactly the built issuer, support ``code`` and serve
https endpoints only (plain http only with ``SSO_ALLOWED_TEST_HTTP``). Metadata
is cached for an hour; a failure is remembered for a minute. JWKS is fetched
with httpx (async, so the event loop never blocks) and turned into PyJWT keys;
an unknown ``kid`` refetches at most once a minute (key rotation).

Deviation from the brief: PyJWKClient fetches with blocking urllib, so the
same caching is implemented here on httpx + ``jwt.PyJWKSet``.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import httpx
import jwt

from core.sso.errors import SsoFlowError

logger = logging.getLogger(__name__)

DISCOVERY_TTL_SECONDS = 3600
DISCOVERY_FAILURE_TTL_SECONDS = 60
JWKS_REFETCH_MIN_SECONDS = 60
HTTP_TIMEOUT_SECONDS = 10.0
_MAX_BODY_BYTES = 512 * 1024

ClientFactory = Callable[[], httpx.AsyncClient]


def default_client_factory() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=False)


@dataclass(frozen=True)
class ProviderMetadata:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str


@dataclass
class _JwksEntry:
    keys: dict[str, Any] = field(default_factory=dict)  # kid -> PyJWK
    fetched_at: float = 0.0


def _endpoint_ok(url: object, allow_http: bool) -> bool:
    if not isinstance(url, str) or len(url) > 2048:
        return False
    lowered = url.lower()
    return lowered.startswith("https://") or (allow_http and lowered.startswith("http://"))


def validate_metadata(doc: object, issuer: str, allow_http: bool) -> ProviderMetadata:
    """Raise ``ValueError(<check>)`` unless the discovery document is acceptable."""
    if not isinstance(doc, dict):
        raise ValueError("document")
    if doc.get("issuer") != issuer:
        raise ValueError("issuer_mismatch")
    response_types = doc.get("response_types_supported")
    if isinstance(response_types, list) and "code" not in response_types:
        raise ValueError("code_unsupported")
    for name in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not _endpoint_ok(doc.get(name), allow_http):
            raise ValueError(f"{name}_insecure")
    return ProviderMetadata(
        issuer=issuer,
        authorization_endpoint=doc["authorization_endpoint"],
        token_endpoint=doc["token_endpoint"],
        jwks_uri=doc["jwks_uri"],
    )


async def _get_json(factory: ClientFactory, url: str) -> Any:
    async with factory() as client:
        response = await client.get(url, headers={"Accept": "application/json"})
    if response.status_code != 200 or len(response.content) > _MAX_BODY_BYTES:
        raise ValueError(f"http_{response.status_code}")
    return response.json()


class DiscoveryCache:
    """Per-process cache of provider metadata and signing keys."""

    def __init__(self, client_factory: ClientFactory = default_client_factory,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._factory = client_factory
        self._clock = clock
        self._metadata: dict[str, tuple[float, ProviderMetadata]] = {}
        self._failures: dict[str, float] = {}
        self._jwks: dict[str, _JwksEntry] = {}

    @property
    def client_factory(self) -> ClientFactory:
        return self._factory

    async def discover(self, issuer: str, allow_http: bool, *, use_cache: bool = True) -> ProviderMetadata:
        """Validated metadata; raises ``ValueError(<check>)`` (admin) on failure."""
        now = self._clock()
        hit = self._metadata.get(issuer)
        if use_cache and hit and now - hit[0] < DISCOVERY_TTL_SECONDS:
            return hit[1]
        failed_at = self._failures.get(issuer)
        if use_cache and failed_at is not None and now - failed_at < DISCOVERY_FAILURE_TTL_SECONDS:
            raise ValueError("recently_unreachable")
        try:
            doc = await _get_json(self._factory, f"{issuer}/.well-known/openid-configuration")
            metadata = validate_metadata(doc, issuer, allow_http)
        except (httpx.HTTPError, ValueError) as exc:
            self._failures[issuer] = now
            check = str(exc) if isinstance(exc, ValueError) else "unreachable"
            logger.warning("SSO discovery failed for issuer %s: %s", issuer, check)
            raise ValueError(check) from None
        self._failures.pop(issuer, None)
        self._metadata[issuer] = (now, metadata)
        return metadata

    async def metadata_for_flow(self, issuer: str, allow_http: bool) -> ProviderMetadata:
        """Like ``discover`` but raises ``SsoFlowError(idp_unreachable)``."""
        try:
            return await self.discover(issuer, allow_http)
        except ValueError:
            raise SsoFlowError("idp_unreachable") from None

    async def _refresh_jwks(self, jwks_uri: str) -> _JwksEntry:
        doc = await _get_json(self._factory, jwks_uri)
        keyset = jwt.PyJWKSet.from_dict(doc) if isinstance(doc, dict) else None
        keys = {k.key_id: k for k in (keyset.keys if keyset else []) if k.key_id}
        entry = _JwksEntry(keys=keys, fetched_at=self._clock())
        self._jwks[jwks_uri] = entry
        return entry

    async def signing_key(self, jwks_uri: str, kid: object) -> Any:
        """The PyJWK for ``kid``; raises ``SsoFlowError`` when unknown or unreachable."""
        if not isinstance(kid, str) or not kid:
            raise SsoFlowError("token_invalid")
        entry = self._jwks.get(jwks_uri)
        if entry and kid in entry.keys:
            return entry.keys[kid]
        if entry and self._clock() - entry.fetched_at < JWKS_REFETCH_MIN_SECONDS:
            raise SsoFlowError("token_invalid")
        try:
            entry = await self._refresh_jwks(jwks_uri)
        except (httpx.HTTPError, ValueError, jwt.PyJWTError):
            raise SsoFlowError("idp_unreachable") from None
        key = entry.keys.get(kid)
        if key is None:
            raise SsoFlowError("token_invalid")
        return key


_cache: Optional[DiscoveryCache] = None


def get_discovery_cache() -> DiscoveryCache:
    global _cache
    if _cache is None:
        _cache = DiscoveryCache()
    return _cache


def set_discovery_cache(cache: Optional[DiscoveryCache]) -> None:
    """Install a cache (tests use an httpx.MockTransport factory)."""
    global _cache
    _cache = cache
