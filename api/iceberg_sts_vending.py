"""Swap static bucket keys for STS-scoped credentials in Iceberg REST responses (CAT-287).

Runs only AFTER the route decided the caller may receive credentials at all
(``api.routes.iceberg_rest.may_receive_storage_credentials``); it never
widens that decision. With ``ICEBERG_STS_ENABLED`` off it returns the payload
untouched, so today's behaviour is unchanged.

With the switch on:

* service accounts whose id is in ``ICEBERG_STS_STATIC_SERVICE_ACCOUNT_IDS``
  (Rust Flight's ``flight-rust-catalog`` until its credential refresh is
  verified) keep the static keys. Only a real service-account principal on an
  auth-enabled deployment qualifies, matched by account id: display names are
  editable by user admins, so they never exempt (L3). With auth disabled
  nobody is exempt;
* everyone else first loses every credential key in ``config`` and
  ``storage-credentials`` (L2, fail closed), then gets credentials minted for
  the table's location prefix in the route's access mode, in both ``config``
  and the spec's ``storage-credentials`` list, plus
  ``s3.session-token-expires-at-ms``. The scope must match the catalog's
  stored location for the table when the route can resolve it (H1);
* any failure raises :class:`core.sts_credentials.StsUnavailable` (never a
  static fallback); the route maps it to 503 or, for writes that already
  applied, a metadata-only answer.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Optional

from config.settings import is_auth_enabled
from core.sts_credentials import StsCredentials, StsSettings, StsUnavailable, get_sts_vendor
from core.sts_session_policy import AccessMode, TableScope, table_scope

logger = logging.getLogger(__name__)

CREDENTIAL_CONFIG_KEYS = frozenset(
    {"s3.access-key-id", "s3.secret-access-key", "s3.session-token",
     "s3.session-token-expires-at-ms", "token"}
)
EXPIRES_AT_KEY = "s3.session-token-expires-at-ms"

LocationResolver = Callable[[], Optional[str]]


def sts_enabled() -> bool:
    return get_sts_vendor().settings.enabled


def strip_credential_keys(config: dict) -> dict:
    """``config`` without credential material (endpoint/region etc. stay)."""
    return {k: v for k, v in config.items()
            if k not in CREDENTIAL_CONFIG_KEYS and "secret" not in k}


def keeps_static_credentials(request: Any, settings: StsSettings) -> bool:
    """Whether this caller is an exempt service account (see module docstring)."""
    if not is_auth_enabled():
        return False
    user = getattr(request.state, "user", None)
    if not getattr(user, "is_service_account", False):
        return False
    user_id = getattr(user, "id", None)
    return user_id is not None and str(user_id).lower() in settings.static_service_account_ids


def _base_config(payload: dict) -> Optional[dict]:
    if isinstance(payload.get("config"), dict):
        return payload["config"]
    creds = payload.get("storage-credentials")
    if isinstance(creds, list) and creds and isinstance(creds[0], dict):
        first = creds[0]
        return first["config"] if isinstance(first.get("config"), dict) else first
    return None


def _resolve_stored_location(resolver: Optional[LocationResolver]) -> Optional[str]:
    if resolver is None:
        return None
    try:
        return resolver()
    except Exception as exc:  # noqa: BLE001 - unknown location fails closed
        logger.error("Cannot resolve stored table location: %s", type(exc).__name__)
        raise StsUnavailable("table location unknown; cannot scope storage credentials") from None


def _scope_location(payload: dict, resolver: Optional[LocationResolver]) -> str:
    """The location to scope to: the catalog's stored one wins (H1)."""
    metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    claimed = metadata.get("location")
    stored = _resolve_stored_location(resolver)
    if claimed and stored and claimed.rstrip("/") != stored.rstrip("/"):
        logger.error("Refusing STS scope: response location %r != stored location %r",
                     claimed, stored)
        raise StsUnavailable("table location mismatch; cannot scope storage credentials")
    location = stored or claimed
    if not location:
        raise StsUnavailable("table location unknown; cannot scope storage credentials")
    return location


def _scope_for(payload: dict, resolver: Optional[LocationResolver]) -> TableScope:
    location = _scope_location(payload, resolver)
    try:
        return table_scope(location, payload.get("metadata-location"))
    except ValueError as exc:
        logger.error("Refusing STS scope for location %r: %s", location, exc)
        raise StsUnavailable("table location cannot be scoped for storage credentials") from None


def _sts_config(base: dict, creds: StsCredentials) -> dict:
    return {
        **strip_credential_keys(base),
        "s3.access-key-id": creds.access_key_id,
        "s3.secret-access-key": creds.secret_access_key,
        "s3.session-token": creds.session_token,
        EXPIRES_AT_KEY: str(creds.expires_at_ms),
    }


def mint_storage_credential(
    base: dict, scope: TableScope, mode: AccessMode,
) -> dict:
    """One spec ``storage-credentials`` entry for ``scope`` (raises StsUnavailable)."""
    creds = get_sts_vendor().credentials_for(
        endpoint=base.get("s3.endpoint", ""), region=base.get("s3.region"),
        scope=scope, mode=mode)
    return {"prefix": scope.location.uri, "config": _sts_config(base, creds)}


def apply_scoped_credentials(
    request: Any, payload: dict, mode: AccessMode,
    location_resolver: Optional[LocationResolver] = None,
) -> dict:
    """``payload`` with static keys replaced by STS credentials (switch on).

    Returns a new dict; raises :class:`StsUnavailable` on any failure.
    """
    settings = get_sts_vendor().settings
    if not settings.enabled:
        return payload
    if keeps_static_credentials(request, settings):
        record_vend("static_exempt", mode)
        return payload
    base = _base_config(payload)
    stripped = strip_static_credentials(payload)
    if base is None or "s3.access-key-id" not in base:
        return stripped  # nothing to replace; never pass static material on (L2)
    try:
        scope = _scope_for(payload, location_resolver)
        entry = mint_storage_credential(base, scope, mode)
    except StsUnavailable:
        record_vend("failed", mode)
        raise
    record_vend("sts", mode)
    out = {**stripped, "storage-credentials": [entry]}
    if isinstance(payload.get("config"), dict):
        out["config"] = {**stripped["config"], **entry["config"]}
    return out


def strip_static_credentials(payload: dict) -> dict:
    """``payload`` without credential keys in ``config`` or ``storage-credentials``."""
    out = {k: v for k, v in payload.items() if k != "storage-credentials"}
    if isinstance(payload.get("config"), dict):
        out["config"] = strip_credential_keys(payload["config"])
    elif "config" in payload:
        out["config"] = {}
    return out


_VEND_COUNTER = None


def record_vend(outcome: str, mode: AccessMode) -> None:
    """Count vending outcomes (sts / static_exempt / failed) per access mode."""
    global _VEND_COUNTER
    try:
        if _VEND_COUNTER is None:
            from prometheus_client import Counter

            _VEND_COUNTER = Counter(
                "catalyst_iceberg_credential_vend_total",
                "Iceberg REST credential vending outcomes with STS on (CAT-287)",
                ["outcome", "mode"],
            )
        _VEND_COUNTER.labels(outcome=outcome, mode=mode.value).inc()
    except Exception as exc:  # noqa: BLE001 - metrics must never fail vending
        logger.debug("credential vend metric failed: %s", exc)
