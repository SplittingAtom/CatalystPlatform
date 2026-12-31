"""Project-scoped Foundry Runtimes for the Project page.

Bridges the Workspaces portal to the compute service (services/compute):
provision / list / hibernate / resume / delete Runtimes and get their connect
URLs. The user's Catalyst JWT is forwarded so the compute service enforces the
same identity + quota + per-user lake credentials.

A Runtime belongs to the Project in its ``project_ref`` (``<owner>/<repo>``),
which compute stores when it creates one. Its name says the same but does not
decide it: ``foo`` begins ``foobar`` (CAT-422).
"""

import asyncio
import os
import re

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..auth import CatalystUser, require_git_user, require_user
from .favorites import purge_project_favorites
from ..http_client import get_client
from ..origin import origin_headers

router = APIRouter(prefix="/projects/{owner}/{repo}")

COMPUTE_SERVICE_URL = os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000").rstrip("/")


def _project_tag(owner: str, repo: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", f"{owner}--{repo}".lower()).strip("-")


def belongs_to(runtime: dict, owner: str, repo: str) -> bool:
    """Git names are case-insensitive. Containers of served models are left
    out: the Deployments page manages those, through serving."""
    return (str(runtime.get("project_ref") or "").lower() == f"{owner}/{repo}".lower()
            and runtime.get("type") != "model")


async def delete_own_runtimes(request: Request, owner: str, repo: str) -> None:
    """The caller's Runtimes of one Project. Without the list nothing may be
    deleted after this: the Runtimes would be left behind."""
    listed = await _compute(request, "GET", "/runtimes")
    if listed.status_code != 200:
        raise HTTPException(status_code=502, detail="cannot list runtimes; the project was not deleted")
    for rt in listed.json():
        if belongs_to(rt, owner, repo):
            await _compute(request, "DELETE", f"/runtimes/{rt['id']}")


async def _compute(request: Request, method: str, path: str,
                   extra_headers: "dict | None" = None, **kwargs):
    token = request.headers.get("Authorization", "")
    try:
        resp = await get_client().request(
            method, f"{COMPUTE_SERVICE_URL}{path}",
            headers={"Authorization": token, **(extra_headers or {})}, timeout=60, **kwargs,
        )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="compute service unavailable")
    return resp


@router.delete("", status_code=204)
async def delete_project(owner: str, repo: str, request: Request,
                         user: CatalystUser = Depends(require_git_user)):
    """Delete a Project (repo) and tear down its Runtimes."""
    # The caller's right first: a refused request must not cost them Runtimes.
    if not await request.app.state.forgejo.is_repo_admin(owner, repo, user.forgejo_username):
        raise HTTPException(status_code=403, detail="you lack admin on this project")
    await delete_own_runtimes(request, owner, repo)
    resp = await request.app.state.forgejo.delete_repo(owner, repo, user.forgejo_username)
    if resp.status_code == 403:
        raise HTTPException(status_code=403, detail="you lack admin on this project")
    if resp.status_code not in (204, 404):
        raise HTTPException(status_code=502, detail=f"delete failed ({resp.status_code})")
    # The repo is gone — drop every user's star for it (spec e9523fa8 D15).
    # Compute checks for itself that it is gone.
    await purge_project_favorites(request, owner, repo)


class ProjectRename(BaseModel):
    name: str = Field(..., min_length=1, max_length=60, pattern=r"^[a-zA-Z0-9._-]+$")


@router.patch("")
async def rename_project(owner: str, repo: str, payload: ProjectRename, request: Request,
                         user: CatalystUser = Depends(require_git_user)):
    resp = await request.app.state.forgejo.rename_repo(
        owner, repo, payload.name, user.forgejo_username)
    if resp.status_code == 403:
        raise HTTPException(status_code=403, detail="you lack admin on this project")
    if resp.status_code not in (200, 201):
        raise HTTPException(status_code=502, detail=f"rename failed ({resp.status_code})")
    return {"name": payload.name}


@router.get("/runtimes")
async def list_runtimes(owner: str, repo: str, request: Request,
                        user: CatalystUser = Depends(require_user)):
    """Runtimes for this Project — ALL members' Runtimes (shared visibility),
    each labeled with its owner and a `mine` flag. Reaching this route already
    required project read access; lifecycle actions stay owner-only in compute.
    """
    resp = await _compute(request, "GET", "/runtimes?all=true")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="cannot list runtimes")
    return [i for i in resp.json() if belongs_to(i, owner, repo)]


@router.get("/runtimes/stream")
async def stream_runtimes(owner: str, repo: str, request: Request,
                          user: CatalystUser = Depends(require_user)):
    """ONE SSE connection carrying status + CPU/memory for every Runtime in
    this Project (spec e9523fa8 D13).

    Which Project a Runtime belongs to is decided here (``belongs_to``), so the
    BFF resolves the ids and compute does the GBAC check per id — the same
    check the per-Runtime stream makes.
    """
    listed = await _compute(request, "GET", "/runtimes?all=true")
    if listed.status_code != 200:
        raise HTTPException(status_code=listed.status_code, detail="cannot list runtimes")
    ids = [str(rt["id"]) for rt in listed.json() if belongs_to(rt, owner, repo)][:24]
    if not ids:
        # Nothing to stream — an empty keep-alive beats a 4xx the client would
        # only retry, and tiles fall back to the list they already have.
        return StreamingResponse(_idle_stream(request), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
    return _sse_proxy(request, "/metrics/runtimes/stream", {"ids": ",".join(ids)})


async def _idle_stream(request: Request):
    """Heartbeat-only stream for a project with no Runtimes."""
    while not await request.is_disconnected():
        yield ": keep-alive\n\n"
        await asyncio.sleep(15)


def _sse_proxy(request: Request, path: str, params: dict[str, str]) -> StreamingResponse:
    """Relay an upstream text/event-stream to the browser with back-pressure."""
    token = request.headers.get("Authorization", "")

    async def gen():
        try:
            async with get_client().stream("GET", f"{COMPUTE_SERVICE_URL}{path}",
                                           headers={"Authorization": token},
                                           params=params, timeout=None) as r:
                if r.status_code != 200:
                    body = (await r.aread()).decode("utf-8", "ignore")[:200]
                    yield f"event: error\ndata: {body}\n\n"
                    return
                async for chunk in r.aiter_raw():
                    if await request.is_disconnected():
                        break
                    yield chunk
        except Exception as e:  # never surface a stack trace to the browser
            yield f"event: error\ndata: {str(e)[:200]}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache", "X-Accel-Buffering": "no",
    })


def _clean_command(v) -> str | None:
    """Run-from-repo panel command — bounded free text."""
    if not v:
        return None
    cmd = str(v).strip()
    if not cmd:
        return None
    if len(cmd) > 4000:
        raise HTTPException(status_code=400, detail="app_command must be at most 4000 characters")
    return cmd


def _clean_port(v) -> int | None:
    if v is None or v == "":
        return None
    try:
        # str() round-trip so floats like 1.5 are rejected, not truncated.
        port = int(str(v))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="app_port must be an integer")
    if not 1 <= port <= 65535:
        raise HTTPException(status_code=400, detail="app_port must be between 1 and 65535")
    return port


def _clean_health(v) -> str | None:
    if not v:
        return None
    path = str(v).strip()
    if not path:
        return None
    if not path.startswith("/") or len(path) > 512:
        raise HTTPException(status_code=400,
                            detail="app_health_path must start with / and be at most 512 characters")
    return path


@router.post("/runtimes", status_code=201)
async def provision_runtime(owner: str, repo: str, request: Request,
                            user: CatalystUser = Depends(require_user)):
    """Provision a Runtime for this Project. Body: {container_id, type?, label?,
    cpus?, memory_mb?, storage_gb?}. The Project repo clone URL is passed so the
    Runtime can clone it at spin-up. ``type`` defaults to development in v1."""
    body = await request.json()
    container_id = body.get("container_id")
    if not container_id:
        raise HTTPException(status_code=400, detail="container_id is required")
    label = re.sub(r"[^a-z0-9-]+", "-", str(body.get("label", "dev")).lower()).strip("-") or "dev"
    name = f"{_project_tag(owner, repo)}--{label}"
    clone_url = f"https://git.atom.splittingatom.io/{owner}/{repo}.git"
    payload = {
        "name": name,
        "type": body.get("type") or "development",
        "runtime_id": container_id,
        "package_id": body.get("package_id"),
        "cpus": body.get("cpus"),
        "memory_mb": body.get("memory_mb"),
        "storage_gb": body.get("storage_gb", 5),
        "project_clone_url": clone_url,
        # Application-type inputs (v1.3): passed through for apps, ignored for dev.
        "subdomain": body.get("subdomain"),
        "access_tier": body.get("access_tier"),
        # Run-from-repo panel process config: compute's resolve_config records
        # these as config_source='panel'; a repo-root foundry.yaml still wins.
        "app_command": _clean_command(body.get("app_command")),
        "app_port": _clean_port(body.get("app_port")),
        "app_health_path": _clean_health(body.get("app_health_path")),
        "always_on": body.get("always_on"),
    }
    # Mint a managed per-user Forgejo token so the Runtime can clone the
    # (possibly private) Project repo at spin-up as the user. After the body was
    # checked, and revoked when compute refuses.
    minted = {}
    try:
        # Compute has not allowed the request yet, so no account is created here.
        if await request.app.state.forgejo.is_account_of(user.forgejo_username, user.email):
            minted = await request.app.state.sync.mint_managed_pat(user.forgejo_username)
    except Exception:
        minted = {}
    payload["project_git_token"] = minted.get("token") or None
    payload = {k: v for k, v in payload.items() if v is not None}
    resp = await _compute(request, "POST", "/runtimes", json=payload,
                          extra_headers=origin_headers(request))
    if resp.status_code not in (200, 201):
        if minted:
            await request.app.state.sync.revoke_managed_pat(
                user.forgejo_username, minted["name"])
        raise HTTPException(status_code=resp.status_code,
                            detail=_detail(resp, "provision failed"))
    return resp.json()


@router.post("/runtimes/{runtime_id}/hibernate")
async def hibernate_runtime(owner: str, repo: str, runtime_id: str, request: Request,
                            user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "POST", f"/runtimes/{runtime_id}/hibernate")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail=_detail(resp, "hibernate failed"))
    return resp.json()


@router.post("/runtimes/{runtime_id}/resume")
async def resume_runtime(owner: str, repo: str, runtime_id: str, request: Request,
                         user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "POST", f"/runtimes/{runtime_id}/start")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail=_detail(resp, "resume failed"))
    return resp.json()


@router.post("/runtimes/{runtime_id}/pause")
async def pause_runtime(owner: str, repo: str, runtime_id: str, request: Request,
                        user: CatalystUser = Depends(require_user)):
    """Freeze a Development Workload (spec e9523fa8 D12). Distinct from
    /resume, which is already un-hibernate."""
    resp = await _compute(request, "POST", f"/runtimes/{runtime_id}/pause")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail=_detail(resp, "pause failed"))
    return resp.json()


@router.post("/runtimes/{runtime_id}/unpause")
async def unpause_runtime(owner: str, repo: str, runtime_id: str, request: Request,
                          user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "POST", f"/runtimes/{runtime_id}/unpause")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail=_detail(resp, "unpause failed"))
    return resp.json()


@router.delete("/runtimes/{runtime_id}", status_code=204)
async def delete_runtime(owner: str, repo: str, runtime_id: str, request: Request,
                         user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "DELETE", f"/runtimes/{runtime_id}")
    if resp.status_code not in (200, 204):
        raise HTTPException(status_code=resp.status_code, detail=_detail(resp, "delete failed"))


@router.get("/runtimes/{runtime_id}/metrics")
async def runtime_metrics(owner: str, repo: str, runtime_id: str, request: Request,
                          user: CatalystUser = Depends(require_user)):
    """Per-Runtime CPU/Memory for the sparkline."""
    resp = await _compute(request, "GET", f"/runtimes/{runtime_id}/metrics")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="no metrics")
    return resp.json()


@router.post("/runtimes/{runtime_id}/commit")
async def commit_runtime(owner: str, repo: str, runtime_id: str, request: Request,
                         user: CatalystUser = Depends(require_user)):
    """Commit & push the Runtime's project files back to the repo."""
    body = await request.json()
    resp = await _compute(request, "POST", f"/runtimes/{runtime_id}/commit", json=body)
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code,
                            detail=_detail(resp, "commit failed"))
    return resp.json()


@router.get("/runtimes/{runtime_id}/logs")
async def runtime_logs(owner: str, repo: str, runtime_id: str, request: Request,
                       tail: int = 200, user: CatalystUser = Depends(require_user)):
    """Recent Runtime logs for the in-UI logs viewer (proxy compute)."""
    resp = await _compute(request, "GET", f"/runtimes/{runtime_id}/logs?tail={tail}")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="logs unavailable")
    return resp.json()


@router.get("/runtimes/{runtime_id}/connect")
async def connect_url(owner: str, repo: str, runtime_id: str, request: Request,
                      user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "GET", f"/runtimes/{runtime_id}/open-url")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="no connect url")
    return resp.json()


@router.get("/runtimes/{runtime_id}/injected-env")
async def runtime_injected_env(owner: str, repo: str, runtime_id: str, request: Request,
                               user: CatalystUser = Depends(require_user)):
    """The env vars injected into this Runtime (proxy compute)."""
    resp = await _compute(request, "GET", f"/runtimes/{runtime_id}/injected-env")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code,
                            detail=_detail(resp, "injected env unavailable"))
    return resp.json()


def _detail(resp, fallback: str) -> str:
    try:
        return resp.json().get("detail", fallback)
    except Exception:
        return fallback
