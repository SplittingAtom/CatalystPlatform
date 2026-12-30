"""``GET /deployments/applications``: the application half of the Deployments
page (CAT-400, spec MGT-1), and the record of when a private application was
last opened (MGT-5).

The portal's backend puts these rows beside the model deployments, which the
serving service lists with the same row shape
(``services/serving/deployments_list_api.py``). Which applications a caller
gets, and what they may do with each, is ``deployment_access`` and nothing
else.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from api.routes.workspaces import require_workspaces_enabled
from core.compute.deploy_origin import FIELDS, bounded
from core.compute.deployment_use import use_view
from models.auth import CurrentUser
from services.compute import deployment_access as da
from services.compute.deployment_access import Action
from services.compute.runtime_rows import attributed_ref, visible_to_member
from services.compute.workspace_membership import get_forgejo, member_workspace_refs

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/deployments", tags=["deployments"])


def _text(v: Any) -> str:
    return str(getattr(v, "value", v) or "")


def _stamp(v: Any) -> Optional[str]:
    return v.isoformat() if hasattr(v, "isoformat") else v


async def _visible(user: CurrentUser, repo: Any) -> list[tuple[Any, str, frozenset]]:
    """(application, role, actions) for every application the caller may see."""
    rows = await run_in_threadpool(
        repo.list_workspaces_for_user, user.id, is_super_admin=True, include_terminated=False)
    rows = [w for w in rows if _text(w.type) == "application"]
    if not getattr(user, "is_super_admin", False):
        # Narrowed first, so that Forgejo is asked about few Workspaces: the
        # caller's own, their Workspaces', and what a group grant opens.
        refs = await member_workspace_refs(user, get_forgejo)
        own = await run_in_threadpool(
            repo.list_workspaces_for_user, user.id, is_super_admin=False,
            include_terminated=False)
        ids = {w.id for w in own} | {w.id for w in visible_to_member(rows, user.id, refs)}
        rows = [w for w in rows if w.id in ids]
    cache: dict = {}
    found = []
    for w in rows:
        role, actions = await da.permitted(w, user, repo, cache=cache)
        if Action.VIEW in actions:
            found.append((w, role, actions))
    return found


def _use(ws: Any, facts: dict, tracked_since: Any) -> dict[str, Any]:
    """Only while it is private are its uses recorded (``note_opened``)."""
    if _text(ws.access_tier) != "private":
        known_since = None
    else:
        known_since = tracked_since
        if known_since and facts.get("private_since"):
            known_since = max(known_since, facts["private_since"])
    return use_view(last_used_at=facts.get("last_opened_at"), known_since=known_since,
                    activity=(ws.created_at, ws.last_started_at, facts.get("deployed_at")))


def _row(ws: Any, user: CurrentUser, role: str, actions: frozenset, facts: dict,
         tracked_since: Any) -> dict[str, Any]:
    project_ref = getattr(ws, "project_ref", None) or ""
    deploy = None
    if facts.get("deployed_at"):
        deploy = {"kind": facts["kind"], "status": facts["status"],
                  "at": _stamp(facts["deployed_at"]), "by": facts.get("deployed_by"),
                  **{f: facts.get(f) for f in FIELDS}}
    elif facts.get("created"):   # never deployed again since it was created
        deploy = {"kind": "create", "status": "succeeded", "at": _stamp(ws.created_at),
                  "by": facts.get("created_by"), **bounded(facts["created"])}
    return {
        "kind": "application", "id": str(ws.id), "runtime_id": str(ws.id),
        "name": ws.name.split("--", 1)[-1], "full_name": ws.name,
        "workspace": attributed_ref(ws), "project": project_ref.partition("/")[2],
        "status": _text(ws.status), "status_message": ws.status_message or "",
        "subdomain": ws.subdomain, "access": _text(ws.access_tier) or "private",
        "owner_id": str(ws.owner_id), "owner_name": ws.owner_name,
        "mine": str(ws.owner_id) == str(user.id), "locked": bool(ws.locked),
        "cpus": float(ws.cpus), "memory_mb": int(ws.memory_mb), "storage_gb": int(ws.storage_gb),
        "commit": facts.get("commit"), "version": None,
        "created_at": _stamp(ws.created_at), "last_deploy": deploy,
        "use": _use(ws, facts, tracked_since),
        "role": role, "actions": sorted(a.value for a in actions),
    }


@router.get("/applications")
async def list_applications(user: CurrentUser = Depends(get_current_user),
                            _: None = Depends(require_workspaces_enabled)):
    repo = ws_routes.get_repository()
    visible = await _visible(user, repo)
    facts = await run_in_threadpool(repo.deployment_facts, [w.id for w, _r, _a in visible])
    since = await run_in_threadpool(repo.use_tracked_since)
    return {"deployments": [_row(w, user, role, actions, facts.get(str(w.id), {}), since)
                            for w, role, actions in visible]}


# ── Recording uses ──────────────────────────────────────────────────────────

# One page view is many requests, each of them through the sign-in check.
OPENED_EVERY_SECONDS = 600
TRACKING_EVERY_SECONDS = 60
_opened: dict[UUID, float] = {}


async def note_opened(repo: Any, ws: Any, user: CurrentUser) -> None:
    """Called for each request to an application, before its tier is enforced.
    The owner of a private one is let in and nobody else is, so exactly their
    requests count. Never fails the request."""
    if _text(ws.access_tier) != "private" or str(ws.owner_id) != str(user.id):
        return
    now = time.monotonic()
    if now - _opened.get(ws.id, float("-inf")) < OPENED_EVERY_SECONDS:
        return
    try:
        await run_in_threadpool(repo.note_opened, ws.id)
        _opened[ws.id] = now
    except Exception as e:
        logger.warning("use of %s not recorded: %s", ws.slug, type(e).__name__)


async def _track() -> None:
    while True:
        try:
            await run_in_threadpool(ws_routes.get_repository().note_use_tracking)
        except Exception as e:
            logger.warning("use tracking not recorded: %s", type(e).__name__)
        await asyncio.sleep(TRACKING_EVERY_SECONDS)


_task: Optional[asyncio.Task] = None


def start_use_tracking() -> None:
    global _task
    _task = asyncio.get_running_loop().create_task(_track())
