"""Which volumes are left over from a deleted Runtime (CAT-416).

Deleting a Runtime keeps its volume for a while, so it can be recovered. The
reconciler then purges it, and the Storage page can purge it sooner. A Runtime
that is merely failing is not deleted, however long it has been failing: its
volume is the only copy of what is on it.
"""

from __future__ import annotations

from typing import Any


def is_deleted(ws: Any) -> bool:
    """Somebody deleted this Runtime, or it is gone from the cluster.

    ``terminated_at`` is set when a deletion is requested, so a deletion that
    failed or was cut off half-way counts. A Runtime that is started, stopped
    or comes up after that is in use again, which clears it."""
    status = str(getattr(ws.status, "value", ws.status))
    return status == "terminated" or (
        status in ("terminating", "error") and getattr(ws, "terminated_at", None) is not None)
