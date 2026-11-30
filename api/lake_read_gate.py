"""Lake-read GBAC gate for request handlers (CAT-253).

Rule and mode live in :mod:`core.lake_read_gate` (shared with the owner
checks of scheduler and Feature Store jobs): reading lake data needs ``query``
module access >= reader; super admins pass. Mode ``enforce`` answers 403
``POLICY_DENIED``; ``audit`` logs and counts the would-deny; ``off`` skips.

Every lake-read route calls :func:`require_lake_read`; the ``duckdb-query``
worker mounts the same query router, so it enforces too. The Rust Flight
server applies the same rule (``rust-flight/src/lake_gate.rs``).
"""

from __future__ import annotations

from fastapi import Request

from api.query_errors import QueryHTTPException
from core import lake_read_gate as _core
from core.lake_read_gate import FLAG_KEY, may_read_lake  # noqa: F401 - re-exported

DENIED_MESSAGE = "Query access required: your account lacks reader access to the query module."


def require_lake_read(request: Request, engine: str = "duckdb") -> None:
    """Enforce or audit the lake-read rule for the caller of ``request``."""
    user = getattr(getattr(request, "state", None), "user", None)
    if not _core.lake_read_allowed(user, engine=engine):
        raise QueryHTTPException(403, "POLICY_DENIED", DENIED_MESSAGE)
