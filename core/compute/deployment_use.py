"""Has a deployment been used in the last 30 days (CAT-400, spec MGT-5)?

Three answers, and the third matters most: ``unknown``. Uses are recorded only
since the platform began to record them (and, for an application, only while it
is private: see ``DeploymentsMixin.note_opened``). Until 30 days of records
exist, silence proves nothing, and it is never reported as unused.

Nothing is stopped or deleted because of this. It feeds a filter.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

UNUSED_DAYS = 30
# The recorder says it is alive every minute or so. A longer silence than this
# means uses may have been missed, and the record starts again after it.
MAX_GAP_SECONDS = 3600


def _utc(v: Optional[datetime]) -> Optional[datetime]:
    if v is None:
        return None
    return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


def _latest(*values: Optional[datetime]) -> Optional[datetime]:
    known = [u for u in map(_utc, values) if u is not None]
    return max(known) if known else None


def use_view(*, last_used_at: Optional[datetime], known_since: Optional[datetime],
             activity: "tuple[Optional[datetime], ...]" = (),
             now: Optional[datetime] = None) -> dict[str, Any]:
    """``state`` is ``active``, ``unused`` or ``unknown``.

    ``known_since``: from when on every use would have been recorded; None when
    uses are not recorded. ``activity``: other signs of life (created, started,
    deployed); a deployment made yesterday is not unused."""
    limit = (now or datetime.now(timezone.utc)) - timedelta(days=UNUSED_DAYS)
    alive, since = _latest(last_used_at, *activity), _utc(known_since)
    if alive is not None and alive > limit:
        state = "active"
    elif since is not None and since <= limit:
        state = "unused"
    else:
        state = "unknown"
    used = _utc(last_used_at)
    return {"state": state, "days": UNUSED_DAYS,
            "last_used_at": used.isoformat() if used else None,
            "known_since": since.isoformat() if since else None}
