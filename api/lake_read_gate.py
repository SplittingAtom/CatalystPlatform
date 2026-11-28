"""Lake-read GBAC gate for the DuckDB query endpoints (CAT-253).

Rule: reading lake data needs ``query`` module access >= reader from the
caller's own principal; super admins pass. Rollout is controlled by the
``query_engine_gbac_enforced`` feature flag (default OFF):

* OFF   - audit: a would-deny is logged and counted
          (``catalyst_lake_read_gbac_would_deny_total{engine}``), never blocked.
* ON    - enforce: 403 ``POLICY_DENIED``.

Every lake-read route in ``api.routes.query`` calls :func:`require_lake_read`;
the ``duckdb-query`` worker mounts that same router, so it enforces too. The
Rust Flight server applies the same rule (``rust-flight/src/lake_gate.rs``).
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import Request

from api.middleware.query_offload import _FlagCache, _default_flag_reader
from api.query_errors import QueryHTTPException
from core.permissions import can_read
from models.auth import CurrentUser

logger = logging.getLogger(__name__)

FLAG_KEY = "query_engine_gbac_enforced"
DENIED_MESSAGE = "Query access required: your account lacks reader access to the query module."
_MODULE = "query"

_flag = _FlagCache(_default_flag_reader, key=FLAG_KEY)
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


def may_read_lake(user: Optional[CurrentUser]) -> bool:
    """The rule itself. No resolved principal fails closed."""
    return user is not None and can_read(user, _MODULE)


def require_lake_read(request: Request, engine: str = "duckdb") -> None:
    """Enforce (flag ON) or audit (flag OFF) the lake-read rule for this caller."""
    user = getattr(getattr(request, "state", None), "user", None)
    if may_read_lake(user):
        return
    who = str(getattr(user, "id", None) or "unauthenticated")
    if _flag.enabled():
        logger.warning("Lake read denied (query access required) principal=%s", who)
        raise QueryHTTPException(403, "POLICY_DENIED", DENIED_MESSAGE)
    logger.warning("Lake read would be denied (audit mode) principal=%s", who)
    _record_would_deny(engine)
