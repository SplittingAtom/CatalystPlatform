"""Lake-read GBAC rule and its rollout mode (CAT-253, M7).

Rule: reading lake data needs ``query`` module access >= reader from the
principal (the caller, or the owner of a job that runs later); super admins
pass. No principal fails the rule.

Mode (:func:`gate_mode`):

* env ``LAKE_READ_GBAC=off|audit|enforce`` pins the mode and overrides the DB
  flag. An unrecognised value fails safe to ``enforce``.
* otherwise the DB flag ``query_engine_gbac_enforced``: on -> ``enforce``,
  off -> ``audit``.
* while the flag has never been read successfully (App DB unreachable at
  startup) the mode is ``enforce`` when ``LAKE_READ_GBAC_DEFAULT=enforce``,
  else ``audit``. After one successful read the last known value is kept
  across read failures.

``audit`` logs and counts a would-deny
(``catalyst_lake_read_gbac_would_deny_total{engine}``) but allows; ``off``
skips the rule entirely.

The request gate (``api.lake_read_gate.require_lake_read``) and the owner
checks for scheduler/feature jobs share :func:`lake_read_allowed`.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Callable, Optional

from core.permissions import can_read

logger = logging.getLogger(__name__)

FLAG_KEY = "query_engine_gbac_enforced"
FLAG_TTL_SECONDS = 5.0
PIN_ENV = "LAKE_READ_GBAC"
DEFAULT_ENV = "LAKE_READ_GBAC_DEFAULT"
MODES = ("off", "audit", "enforce")
_MODULE = "query"


class GateFlagCache:
    """DB flag cached for a few seconds, with an explicit unknown state.

    :meth:`state` is None until the flag has been read successfully once.
    """

    def __init__(self, reader: Callable[[str], bool], ttl: float = FLAG_TTL_SECONDS, key: str = FLAG_KEY):
        self._reader = reader
        self._key = key
        self._ttl = ttl
        self._value: Optional[bool] = None
        self._checked: Optional[float] = None

    def state(self) -> Optional[bool]:
        now = time.monotonic()
        if self._checked is None or now - self._checked >= self._ttl:
            try:
                self._value = bool(self._reader(self._key))
            except Exception as exc:  # noqa: BLE001 - keep the last known (or unknown) value
                logger.warning("Cannot read flag %s (%s); keeping %s", self._key, exc, self._value)
            self._checked = now
        return self._value


def _default_flag_reader(key: str) -> bool:
    from config.settings import is_feature_enabled

    # strict: a DB outage must surface as "unknown", not as the env default False.
    return is_feature_enabled(key, strict=True)


_flag = GateFlagCache(_default_flag_reader)


def _pinned_mode() -> Optional[str]:
    raw = os.getenv(PIN_ENV)
    if raw is None or not raw.strip():
        return None
    value = raw.strip().lower()
    if value in MODES:
        return value
    logger.error("%s=%r is not one of %s; failing safe to enforce", PIN_ENV, raw, "|".join(MODES))
    return "enforce"


def gate_mode() -> str:
    """Current mode: ``off``, ``audit`` or ``enforce`` (see module docstring)."""
    pinned = _pinned_mode()
    if pinned is not None:
        return pinned
    state = _flag.state()
    if state is None:
        default = (os.getenv(DEFAULT_ENV) or "").strip().lower()
        return "enforce" if default == "enforce" else "audit"
    return "enforce" if state else "audit"


_COUNTER = None


def _record_would_deny(engine: str) -> None:
    global _COUNTER
    try:
        if _COUNTER is None:
            from prometheus_client import Counter

            _COUNTER = Counter(
                "catalyst_lake_read_gbac_would_deny_total",
                "Lake reads the query-access rule would deny (CAT-253)",
                ["engine"],
            )
        _COUNTER.labels(engine=engine).inc()
    except Exception as exc:  # noqa: BLE001 - metrics must never fail a query
        logger.debug("would-deny metric failed: %s", exc)


def may_read_lake(principal: Any) -> bool:
    """The rule itself. No resolved principal fails closed."""
    return principal is not None and can_read(principal, _MODULE)


def lake_read_allowed(principal: Any, engine: str = "duckdb", context: str = "request") -> bool:
    """Apply the rule in the current mode: False only when enforcing a denial."""
    mode = gate_mode()
    if mode == "off" or may_read_lake(principal):
        return True
    who = str(getattr(principal, "id", None) or "unauthenticated")
    if mode == "enforce":
        logger.warning("Lake read denied (query access required) principal=%s context=%s", who, context)
        return False
    logger.warning("Lake read would be denied (audit mode) principal=%s context=%s", who, context)
    _record_would_deny(engine)
    return True
