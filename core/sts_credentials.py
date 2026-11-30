"""Short-lived, table-scoped S3 credentials from MinIO STS AssumeRole (CAT-287).

Off by default (``ICEBERG_STS_ENABLED``). When on, the Iceberg REST routes
stop vending the long-lived per-bucket keys from ``storage_buckets`` to
external callers and vend credentials minted here instead:

* signed by a dedicated MinIO user (``ICEBERG_STS_ACCESS_KEY`` /
  ``ICEBERG_STS_SECRET_KEY``, k8s Secret ``catalyst-sts-minio``). The bucket
  keys cannot sign: MinIO answered AccessDenied to AssumeRole with them
  (feasibility probe 2026-11-29, see docs/security-wave/sts-runbook.md);
* narrowed by an inline session policy to one table prefix and access mode
  (:mod:`core.sts_session_policy`); the result is the intersection with the
  signing user's own policy;
* cached per (endpoint, signer, scope, mode) and re-minted when less than
  :attr:`StsCredentialVendor.refresh_margin_seconds` of lifetime remains, so
  every vended credential has at least that much left.

Failures raise :class:`StsUnavailable` with a message that is safe to return
to clients; nothing here logs or formats a secret.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, Mapping, Optional, Protocol

from core.sts_session_policy import AccessMode, TableScope, build_session_policy

logger = logging.getLogger(__name__)

DEFAULT_DURATION_SECONDS = 3600
MIN_DURATION_SECONDS = 900  # MinIO / AWS minimum for AssumeRole
MAX_DURATION_SECONDS = 43200
# Rust Flight renews a table's provider when its credentials have less than
# this left (rust-flight/src/query/refreshing_table.rs CREDENTIAL_RENEWAL_MARGIN).
FLIGHT_RENEWAL_MARGIN_SECONDS = 600
# Never vend credentials with less than this left: flight's renewal window
# plus slack for its catalog re-check interval (L4). A renewing flight then
# always gets credentials newer than the ones it holds.
MIN_REFRESH_MARGIN_SECONDS = FLIGHT_RENEWAL_MARGIN_SECONDS + 300
# Shorter lifetimes leave too little between the refresh margin and expiry;
# configured values in [MIN_DURATION_SECONDS, this) are raised to it (L4).
MIN_EFFECTIVE_DURATION_SECONDS = 2 * MIN_REFRESH_MARGIN_SECONDS
DEFAULT_MAX_ENTRIES = 1024
_TRUE = frozenset({"1", "true", "yes", "on"})


class StsUnavailable(Exception):
    """Scoped credentials could not be produced. The message is client-safe."""


@dataclass(frozen=True)
class StsCredentials:
    access_key_id: str
    secret_access_key: str = field(repr=False)
    session_token: str = field(repr=False)
    expires_at_ms: int = 0


def _parse_duration(raw: Optional[str]) -> int:
    try:
        value = int((raw or "").strip())
    except ValueError:
        return DEFAULT_DURATION_SECONDS
    if not MIN_DURATION_SECONDS <= value <= MAX_DURATION_SECONDS:
        return DEFAULT_DURATION_SECONDS
    if value < MIN_EFFECTIVE_DURATION_SECONDS:
        logger.warning("ICEBERG_STS_DURATION_SECONDS=%d is below the %d s minimum; using %d",
                       value, MIN_EFFECTIVE_DURATION_SECONDS, MIN_EFFECTIVE_DURATION_SECONDS)
        return MIN_EFFECTIVE_DURATION_SECONDS
    return value


def _parse_account_ids(raw: Optional[str]) -> frozenset[str]:
    """Service-account ids (UUIDs, lower-cased); anything else is dropped (L3)."""
    ids = set()
    for item in (raw or "").split(","):
        item = item.strip()
        if not item:
            continue
        try:
            ids.add(str(uuid.UUID(item)))
        except ValueError:
            logger.warning("Ignoring non-UUID entry in ICEBERG_STS_STATIC_SERVICE_ACCOUNT_IDS")
    return frozenset(ids)


@dataclass(frozen=True)
class StsSettings:
    enabled: bool
    access_key: Optional[str]
    secret_key: Optional[str] = field(repr=False)
    endpoint: Optional[str]
    region: str
    duration_seconds: int
    # Service-account ids (not names: names are editable by user admins, L3).
    static_service_account_ids: frozenset[str]

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "StsSettings":
        endpoint = (env.get("ICEBERG_STS_ENDPOINT") or "").strip().rstrip("/") or None
        if (env.get("ICEBERG_STS_STATIC_SERVICE_ACCOUNTS") or "").strip():
            logger.warning("ICEBERG_STS_STATIC_SERVICE_ACCOUNTS (names) is ignored; "
                           "set ICEBERG_STS_STATIC_SERVICE_ACCOUNT_IDS")
        return cls(
            enabled=(env.get("ICEBERG_STS_ENABLED") or "").strip().lower() in _TRUE,
            access_key=(env.get("ICEBERG_STS_ACCESS_KEY") or "").strip() or None,
            secret_key=(env.get("ICEBERG_STS_SECRET_KEY") or "").strip() or None,
            endpoint=endpoint,
            region=(env.get("ICEBERG_STS_REGION") or "").strip() or "us-east-1",
            duration_seconds=_parse_duration(env.get("ICEBERG_STS_DURATION_SECONDS")),
            static_service_account_ids=_parse_account_ids(
                env.get("ICEBERG_STS_STATIC_SERVICE_ACCOUNT_IDS")),
        )


class StsClient(Protocol):
    def assume_role(
        self, *, endpoint: str, region: str, access_key: str, secret_key: str,
        policy_json: str, duration_seconds: int,
    ) -> StsCredentials: ...


class Boto3StsClient:
    """AssumeRole against a MinIO endpoint via boto3 (MinIO ignores RoleArn)."""

    def assume_role(
        self, *, endpoint: str, region: str, access_key: str, secret_key: str,
        policy_json: str, duration_seconds: int,
    ) -> StsCredentials:
        import boto3
        from botocore.config import Config

        client = boto3.client(
            "sts", endpoint_url=endpoint, region_name=region,
            aws_access_key_id=access_key, aws_secret_access_key=secret_key,
            config=Config(connect_timeout=3, read_timeout=5, retries={"max_attempts": 2}),
        )
        answer = client.assume_role(
            RoleArn="arn:xxx:xxx:xxx:xxxx", RoleSessionName="catalyst-iceberg",
            Policy=policy_json, DurationSeconds=duration_seconds,
        )
        creds = answer["Credentials"]
        return StsCredentials(
            access_key_id=creds["AccessKeyId"],
            secret_access_key=creds["SecretAccessKey"],
            session_token=creds["SessionToken"],
            expires_at_ms=int(creds["Expiration"].timestamp() * 1000),
        )


def _error_summary(exc: Exception) -> str:
    """Error class and code only: exception text may echo request material."""
    response = getattr(exc, "response", None)
    code = response.get("Error", {}).get("Code") if isinstance(response, dict) else None
    return f"{type(exc).__name__}{f' ({code})' if code else ''}"


CacheKey = tuple[str, str, TableScope, AccessMode]


class StsCredentialVendor:
    """Mints and caches scoped credentials. Thread-safe."""

    def __init__(
        self, settings: StsSettings, client: StsClient, *,
        clock: Callable[[], float] = time.time, max_entries: int = DEFAULT_MAX_ENTRIES,
    ) -> None:
        self._settings = settings
        self._client = client
        self._clock = clock
        self._max_entries = max(1, max_entries)
        self._cache: dict[CacheKey, StsCredentials] = {}
        self._lock = threading.Lock()

    @property
    def settings(self) -> StsSettings:
        return self._settings

    @property
    def refresh_margin_seconds(self) -> int:
        return max(MIN_REFRESH_MARGIN_SECONDS, self._settings.duration_seconds // 4)

    def cache_size(self) -> int:
        with self._lock:
            return len(self._cache)

    def _fresh(self, creds: StsCredentials) -> bool:
        remaining = creds.expires_at_ms / 1000 - self._clock()
        return remaining > self.refresh_margin_seconds

    def _lookup(self, key: CacheKey) -> Optional[StsCredentials]:
        with self._lock:
            creds = self._cache.get(key)
        return creds if creds is not None and self._fresh(creds) else None

    def _store(self, key: CacheKey, creds: StsCredentials) -> None:
        with self._lock:
            live = {k: v for k, v in self._cache.items() if self._fresh(v) and k != key}
            while len(live) >= self._max_entries:
                live.pop(next(iter(live)))
            self._cache = {**live, key: creds}

    def credentials_for(
        self, *, endpoint: str, region: Optional[str], scope: TableScope, mode: AccessMode,
    ) -> StsCredentials:
        """Credentials for ``scope`` in ``mode`` (cached or freshly minted)."""
        s = self._settings
        if not s.access_key or not s.secret_key:
            raise StsUnavailable("STS signer credentials are not configured")
        sts_endpoint = s.endpoint or endpoint
        if not sts_endpoint:
            raise StsUnavailable("no STS endpoint for this bucket")
        key: CacheKey = (sts_endpoint, s.access_key, scope, mode)
        cached = self._lookup(key)
        if cached is not None:
            return cached
        creds = self._mint(sts_endpoint, region or s.region, scope, mode)
        self._store(key, creds)
        return creds

    def _mint(self, endpoint: str, region: str, scope: TableScope, mode: AccessMode) -> StsCredentials:
        policy = json.dumps(build_session_policy(scope, mode), separators=(",", ":"))
        try:
            creds = self._client.assume_role(
                endpoint=endpoint, region=region, access_key=self._settings.access_key,
                secret_key=self._settings.secret_key, policy_json=policy,
                duration_seconds=self._settings.duration_seconds,
            )
        except Exception as exc:  # noqa: BLE001 - any STS fault fails closed, logged without secrets
            logger.error("STS AssumeRole failed for %s (%s): %s",
                         scope.location.uri, mode.value, _error_summary(exc))
            _record_mint("error")
            raise StsUnavailable("storage credential service unavailable") from None
        if not self._fresh(creds):
            logger.error("STS returned credentials already inside the refresh margin for %s",
                         scope.location.uri)
            raise StsUnavailable("storage credential service returned unusable credentials")
        _record_mint("ok")
        logger.info("Minted STS credentials for %s (%s), expires_at_ms=%d",
                    scope.location.uri, mode.value, creds.expires_at_ms)
        return creds


_MINT_COUNTER = None


def _record_mint(outcome: str) -> None:
    global _MINT_COUNTER
    try:
        if _MINT_COUNTER is None:
            from prometheus_client import Counter

            _MINT_COUNTER = Counter(
                "catalyst_iceberg_sts_mint_total",
                "MinIO STS AssumeRole calls for Iceberg credential vending (CAT-287)",
                ["outcome"],
            )
        _MINT_COUNTER.labels(outcome=outcome).inc()
    except Exception as exc:  # noqa: BLE001 - metrics must never fail vending
        logger.debug("STS mint metric failed: %s", exc)


_VENDOR: Optional[StsCredentialVendor] = None
_VENDOR_LOCK = threading.Lock()


def get_sts_vendor() -> StsCredentialVendor:
    """Process-wide vendor built from the environment on first use."""
    global _VENDOR
    with _VENDOR_LOCK:
        if _VENDOR is None:
            _VENDOR = StsCredentialVendor(StsSettings.from_env(), Boto3StsClient())
        return _VENDOR


def reset_sts_vendor(vendor: Optional[StsCredentialVendor] = None) -> None:
    """Replace (tests) or drop the process-wide vendor."""
    global _VENDOR
    with _VENDOR_LOCK:
        _VENDOR = vendor
