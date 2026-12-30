"""The commit a newly created application runs (CAT-400).

Creating an application clones the project's default branch in the pod, and
nothing recorded which commit that was until the first later deploy. The
reconciler asks once the application is ready and writes it as the first entry
of the deploy history.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 15
_ANSWER = re.compile(r"^COMMIT:([0-9a-f]{7,64}) ([A-Za-z0-9][A-Za-z0-9._/-]{0,199})$", re.M)
_SCRIPT = (
    "cd /home/workspace 2>/dev/null && [ -d .git ] || exit 0; "
    "git config --global --add safe.directory /home/workspace >/dev/null 2>&1; "
    "echo COMMIT:$(git rev-parse --short HEAD 2>/dev/null) "
    "$(git rev-parse --abbrev-ref HEAD 2>/dev/null)")

# Asked already for this start of the application: one without a repository
# must not be asked every minute.
_asked: dict[UUID, Any] = {}


async def record_first_commit(repo: Any, k8s: Any, ws: Any) -> bool:
    """Record it for a READY application that has no history. Never raises."""
    if _asked.get(ws.id, _asked) == ws.last_started_at:
        return False
    try:
        if await asyncio.to_thread(repo.get_deploys, ws.id):
            _asked[ws.id] = ws.last_started_at
            return False
        out = await asyncio.wait_for(
            k8s.exec_in_workspace(ws.namespace, ws.slug, ["sh", "-c", _SCRIPT]), TIMEOUT_SECONDS)
        _asked[ws.id] = ws.last_started_at
        found = _ANSWER.search(out or "")
        if not found:
            return False
        at = ws.ready_at or ws.last_started_at or datetime.now(timezone.utc)
        return await asyncio.to_thread(
            repo.record_first_commit, ws.id, found[1], found[2], at.isoformat())
    except Exception as e:
        logger.debug("first commit of %s not read: %s", ws.slug, type(e).__name__)
        return False
