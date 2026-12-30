"""``GET /deployments``: the model half of the Deployments page (CAT-400, spec
MGT-1), across every project, in the row shape of
``services/compute/deployments.py``.

Which deployments a caller gets, and what they may do with each, is
``deployment_access`` and nothing else. ``calls`` says which application calls
which model. It joins two records with their own rules, so a line is given only
to someone who may see both: a private application is not revealed by the shared
model it calls, nor a private model by the shared application that calls it.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from api.middleware.auth import get_current_user
from core.compute.deploy_origin import FIELDS
from core.compute.deployment_use import use_view
from models.auth import CurrentUser
from services.compute.runtime_rows import visible_to_member
from services.compute.workspace_membership import member_workspace_refs
from services.serving import deployment_access as da
from services.serving.deployment_access import Action
from services.serving.orchestrator import RESOURCE_PROFILES

router = APIRouter(prefix="/deployments", tags=["serving-deployments"])

# Forgejo is asked about each project; not all at once.
_CONCURRENT_CHECKS = 8


def _stamp(v: Any) -> Optional[str]:
    return v.isoformat() if hasattr(v, "isoformat") else v


async def _visible(state, user: CurrentUser) -> list[tuple[dict, str, frozenset]]:
    rows = [d for d in await run_in_threadpool(state.deployments.list_live)
            if da.visible(d, user)]
    gate = asyncio.Semaphore(_CONCURRENT_CHECKS)

    async def check(d: dict) -> tuple[dict, str, frozenset]:
        async with gate:
            return (d, *await da.permitted(state.authz, user, d["workspace"], d["project"], d))

    return [found for found in await asyncio.gather(*(check(d) for d in rows))
            if Action.VIEW in found[2]]


def _row(d: dict, user: CurrentUser, role: str, actions: frozenset, since: Any) -> dict[str, Any]:
    profile = RESOURCE_PROFILES.get(d["resource_profile"], {})
    deploy = None
    if d.get("deployed_at"):
        deploy = {"kind": d["deploy_action"], "status": d["deploy_status"],
                  "at": _stamp(d["deployed_at"]), "by": d.get("deployed_by"),
                  **{f: d.get(f) for f in FIELDS}}
    return {
        "kind": "model", "id": str(d["id"]), "runtime_id": d.get("runtime_id"),
        "name": d["name"], "slug": d["slug"],
        "workspace": d["workspace"], "project": d["project"],
        "status": d["status"], "status_message": d.get("status_message") or "",
        "access": ("public" if d.get("auth_mode") == "public"
                   else d.get("access") or "private"),
        "owner_id": da.owner_of(d), "owner_name": d.get("owner_name"),
        "mine": da.is_owner(d, user), "locked": False,
        "cpus": profile.get("cpus"), "memory_mb": profile.get("memory_mb"), "storage_gb": None,
        "commit": d.get("commit"), "version": d.get("active_version"),
        "created_at": _stamp(d["created_at"]), "last_deploy": deploy,
        "use": use_view(last_used_at=d.get("last_used_at"), known_since=since,
                        activity=(d["created_at"], d.get("deployed_at"))),
        "role": role, "actions": sorted(a.value for a in actions),
    }


async def _calls(state, user: CurrentUser, visible: list[dict]) -> list[dict[str, Any]]:
    by_id = {str(d["id"]): d for d in visible}
    if not by_id:
        return []
    found = [SimpleNamespace(**c) for c in
             await run_in_threadpool(state.deployments.list_calls, list(by_id))]
    if found and not getattr(user, "is_super_admin", False):
        refs = await member_workspace_refs(user, lambda: state.authz)
        found = visible_to_member(found, str(user.id), refs)
    return [{"runtime_id": c.runtime_id, "deployment_id": c.deployment_id,
             **{k: by_id[c.deployment_id][k] for k in ("workspace", "project", "slug", "name")},
             "last_called_at": _stamp(c.last_called_at)} for c in found]


@router.get("")
async def list_deployments(request: Request, user: CurrentUser = Depends(get_current_user)):
    state = request.app.state
    if state.deployments is None:
        raise HTTPException(status_code=503, detail="model registry is not available")
    visible = await _visible(state, user)
    since = await run_in_threadpool(state.deployments.use_tracked_since)
    return {"deployments": [_row(d, user, role, actions, since) for d, role, actions in visible],
            "calls": await _calls(state, user, [d for d, _r, _a in visible]),
            "calls_known_since": _stamp(since)}
