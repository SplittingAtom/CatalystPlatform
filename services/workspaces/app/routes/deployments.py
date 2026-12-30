"""Applications and models in one list, for the Deployments page (CAT-400).

Compute lists the applications and serving the model deployments, each already
limited to what the caller may see; both get the caller's own token. This route
only puts the two side by side and adds what neither knows alone: an
application's address, and which models it calls.

When one of the two does not answer, the other's rows are still returned and
``unavailable`` names what is missing, so that a short list is never taken for
the whole one.
"""

import asyncio

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from ..auth import CatalystUser, require_user
from ..http_client import get_client
from .apps_launcher import APPS_BASE_DOMAIN
from .instances_global import COMPUTE_SERVICE_URL
from .serving import SERVING_SERVICE_URL

router = APIRouter(prefix="/deployments")


async def _read(request: Request, url: str) -> "tuple[int, dict]":
    try:
        resp = await get_client().get(
            url, headers={"Authorization": request.headers.get("Authorization", "")}, timeout=60)
        body = resp.json() if resp.status_code == 200 else {}
        return resp.status_code, body if isinstance(body, dict) else {}
    except (httpx.HTTPError, ValueError):
        return 502, {}


@router.get("")
async def list_deployments(request: Request, user: CatalystUser = Depends(require_user)):
    (app_status, apps), (model_status, models) = await asyncio.gather(
        _read(request, f"{COMPUTE_SERVICE_URL}/deployments/applications"),
        _read(request, f"{SERVING_SERVICE_URL}/deployments"))
    if 401 in (app_status, model_status):
        raise HTTPException(status_code=401, detail="Not authenticated")
    if app_status != 200 and model_status != 200:
        raise HTTPException(status_code=502, detail="deployments are unavailable")

    calls: dict[str, list] = {}
    for call in models.get("calls") or []:
        calls.setdefault(call["runtime_id"], []).append(
            {k: v for k, v in call.items() if k != "runtime_id"})
    rows = []
    for app in apps.get("deployments") or []:
        subdomain = app.get("subdomain")
        rows.append({**app, "calls": calls.get(app["id"], []),
                     "url": f"https://{subdomain}.{APPS_BASE_DOMAIN}" if subdomain else None})
    rows.extend(models.get("deployments") or [])
    return {
        "deployments": rows,
        "calls_known_since": models.get("calls_known_since"),
        "unavailable": [kind for kind, status in (
            ("applications", app_status), ("models", model_status)) if status != 200],
    }
