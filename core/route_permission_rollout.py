"""Log-first switch for route permission guards added to live routes (CAT-371).

Some route groups shipped without a permission check, so accounts that lack
the grant may be using them. Their guards are declared with ``log_first=True``
(``api.middleware.permissions.require_access``): until enforcement is on, a
denial is logged and counted
(``catalyst_route_permission_would_deny_total{module,level}``) and the request
goes through.

* env ``ROUTE_PERMISSIONS=audit|enforce`` pins the mode and overrides the flag;
  an unrecognised value fails safe to ``enforce``.
* otherwise the DB flag ``route_permissions_enforced``: fresh installs have it
  on, existing ones get it off from the migration and turn it on once the log
  is clean.
* while the flag has never been read successfully the guards enforce.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from core.lake_read_gate import GateFlagCache

logger = logging.getLogger(__name__)

FLAG_KEY = "route_permissions_enforced"
PIN_ENV = "ROUTE_PERMISSIONS"


def _read_flag(key: str) -> bool:
    from config.settings import is_feature_enabled_strict

    # strict: a DB outage must surface as "unknown", not as False.
    return is_feature_enabled_strict(key)


_flag = GateFlagCache(_read_flag, key=FLAG_KEY)
_counter = None


def enforced() -> bool:
    """Whether a log-first guard refuses what it denies."""
    pinned = (os.getenv(PIN_ENV) or "").strip().lower()
    if pinned:
        if pinned not in ("audit", "enforce"):
            logger.error("%s is not audit or enforce; failing safe to enforce", PIN_ENV)
        return pinned != "audit"
    return _flag.state() is not False


def record_would_deny(principal: Any, module: str, level: str, method: str, route: str) -> None:
    """Say who would have been refused what: ids and route templates only."""
    global _counter
    kind = "service_account" if getattr(principal, "is_service_account", False) else "user"
    logger.warning(
        "Route permission would be denied (log only) principal=%s kind=%s needs=%s:%s route=%s %s",
        getattr(principal, "id", None), kind, module, level, method, route,
    )
    try:
        if _counter is None:
            from prometheus_client import Counter

            _counter = Counter(
                "catalyst_route_permission_would_deny_total",
                "Requests a log-first route guard would refuse (CAT-371)",
                ["module", "level"],
            )
        _counter.labels(module=module, level=level).inc()
    except Exception as exc:  # noqa: BLE001 - metrics must never fail a request
        logger.debug("would-deny metric failed: %s", exc)
