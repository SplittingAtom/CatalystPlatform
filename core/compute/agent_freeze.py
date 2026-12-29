"""Catalyst Agents are being retired (CAT-385): nothing new may be created or run.

Reading, stopping, disarming and deleting keep working. ``COMPUTE_AGENTS_FROZEN=0``
lifts the freeze; ``COMPUTE_MAX_AGENT_RUNTIMES=0`` never could, it means unlimited.
"""

from __future__ import annotations

import os

from fastapi import Depends, HTTPException

from api.middleware.auth import get_current_user

MESSAGE = ("Catalyst Agents are being retired, so new agents, sessions, runs and Reactions "
           "can no longer be created here. Use Kaiju to build and run agents. "
           "Existing sessions and definitions can still be read.")


def agents_frozen() -> bool:
    return os.environ.get("COMPUTE_AGENTS_FROZEN", "").strip().lower() not in ("0", "false", "no", "off")


def refuse_if_frozen() -> None:
    if agents_frozen():
        raise HTTPException(status_code=410, detail=MESSAGE)


def refuse_new_agent_work(_user=Depends(get_current_user)) -> None:
    """Route dependency. Depends on the user so a caller who is not signed in still gets 401."""
    refuse_if_frozen()
