"""Id-addressed Runtime actions for the global Runtimes overview page.

Unlike the project-scoped routes in instances.py, these act on a Runtime by its
id alone (no owner/repo), so the top-level Runtimes page can Connect, view Logs,
Hibernate/Resume, and Delete any of the user's Runtimes. Each proxies the
compute service, which enforces the same identity + ownership.
"""

import os
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from ..auth import CatalystUser, require_user
from ..http_client import get_client
from ..origin import origin_headers
from .metrics import _sse_proxy

router = APIRouter(prefix="/runtimes")

COMPUTE_SERVICE_URL = os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000").rstrip("/")


async def _compute(request: Request, method: str, path: str):
    token = request.headers.get("Authorization", "")
    try:
        return await get_client().request(method, f"{COMPUTE_SERVICE_URL}{path}",
                                          headers={"Authorization": token}, timeout=60)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="compute service unavailable")


@router.get("/quota")
async def quota(request: Request, user: CatalystUser = Depends(require_user)):
    """Running caps + the caller's usage for the New Workload preflight.
    Declared first so the literal path wins over ``/{runtime_id}``."""
    resp = await _compute(request, "GET", "/runtimes/quota")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="quota unavailable")
    return resp.json()


@router.post("/{runtime_id}/hibernate")
async def hibernate(runtime_id: str, request: Request,
                    user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "POST", f"/runtimes/{runtime_id}/hibernate")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="hibernate failed")
    return resp.json()


@router.post("/{runtime_id}/resume")
async def resume(runtime_id: str, request: Request,
                 user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "POST", f"/runtimes/{runtime_id}/start")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail=_reason(resp, "resume failed"))
    return resp.json()


@router.post("/{runtime_id}/pause")
async def pause(runtime_id: str, request: Request,
                user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "POST", f"/runtimes/{runtime_id}/pause")
    if resp.status_code != 200:
        # Pause refusals carry the reason (wrong type, PID-1 server, flag off);
        # a generic "pause failed" would throw that away.
        detail = "pause failed"
        try:
            detail = resp.json().get("detail", detail)
        except Exception:
            pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


@router.post("/{runtime_id}/unpause")
async def unpause(runtime_id: str, request: Request,
                  user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "POST", f"/runtimes/{runtime_id}/unpause")
    if resp.status_code != 200:
        # Pause refusals carry the reason (wrong type, PID-1 server, flag off);
        # a generic "unpause failed" would throw that away.
        detail = "unpause failed"
        try:
            detail = resp.json().get("detail", detail)
        except Exception:
            pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


@router.delete("/{runtime_id}", status_code=204)
async def delete(runtime_id: str, request: Request,
                 user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "DELETE", f"/runtimes/{runtime_id}")
    if resp.status_code not in (200, 204):
        raise HTTPException(status_code=resp.status_code, detail=_reason(resp, "delete failed"))


def _reason(resp, fallback: str) -> str:
    """Compute's own words for a refusal (locked, not yours, busy)."""
    try:
        detail = resp.json().get("detail")
    except Exception:
        return fallback
    return detail if isinstance(detail, str) and detail else fallback


@router.post("/{runtime_id}/stop")
async def stop(runtime_id: UUID, request: Request,
               user: CatalystUser = Depends(require_user)):
    """Stop an application (which cannot hibernate). Compute decides who may."""
    resp = await _compute(request, "POST", f"/runtimes/{runtime_id}/stop")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail=_reason(resp, "stop failed"))
    return resp.json()


@router.post("/{runtime_id}/commit")
async def commit(runtime_id: str, request: Request,
                 user: CatalystUser = Depends(require_user)):
    body = await request.json()
    token = request.headers.get("Authorization", "")
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(f"{COMPUTE_SERVICE_URL}/runtimes/{runtime_id}/commit",
                                     headers={"Authorization": token}, json=body)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="compute service unavailable")
    if resp.status_code != 200:
        detail = "commit failed"
        try: detail = resp.json().get("detail", detail)
        except Exception: pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


@router.get("/{runtime_id}/pv-files")
async def pv_files(runtime_id: str, request: Request, path: str = "",
                   user: CatalystUser = Depends(require_user)):
    """Deploy-Model wizard PV picker (spec fb278c86 D7) — proxy compute,
    which enforces owner-only/running-only/argv-only."""
    from urllib.parse import quote
    resp = await _compute(request, "GET",
                          f"/runtimes/{runtime_id}/pv-files?path={quote(path)}")
    if resp.status_code != 200:
        detail = "volume browse failed"
        try:
            detail = resp.json().get("detail", detail)
        except Exception:
            pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


@router.get("/{runtime_id}/git")
async def git_status(runtime_id: str, request: Request, files: bool = False,
                     user: CatalystUser = Depends(require_user)):
    """Git bar data for the wrapper page and row badges (proxy compute)."""
    resp = await _compute(request, "GET",
                          f"/runtimes/{runtime_id}/git?files={str(files).lower()}")
    if resp.status_code != 200:
        detail = "git status unavailable"
        try:
            detail = resp.json().get("detail", detail)
        except Exception:
            pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


@router.get("/{runtime_id}/connect")
async def connect(runtime_id: str, request: Request,
                  user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "GET", f"/runtimes/{runtime_id}/open-url")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="no connect url")
    return resp.json()


@router.get("/{runtime_id}/ssh")
async def ssh_info(runtime_id: str, request: Request,
                   user: CatalystUser = Depends(require_user)):
    """SSH connection details. Preserve compute's status + detail — the
    portal renders the 409 reason ("not running" vs "wrong type") verbatim."""
    resp = await _compute(request, "GET", f"/runtimes/{runtime_id}/ssh")
    if resp.status_code != 200:
        detail = "ssh info unavailable"
        try:
            detail = resp.json().get("detail", detail)
        except Exception:
            pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


@router.get("/{runtime_id}/logs")
async def logs(runtime_id: str, request: Request, tail: int = 200,
               user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "GET", f"/runtimes/{runtime_id}/logs?tail={tail}")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="logs unavailable")
    return resp.json()


@router.get("/{runtime_id}/logs/stream")
async def logs_stream(runtime_id: str, request: Request,
                      user: CatalystUser = Depends(require_user)):
    """Live pod-log SSE relay (spec 18a40ef3); query params pass through."""
    return _sse_proxy(request, f"/runtimes/{runtime_id}/logs/stream")


@router.get("/{runtime_id}/metrics")
async def metrics(runtime_id: str, request: Request,
                  user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "GET", f"/runtimes/{runtime_id}/metrics")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="no metrics")
    return resp.json()


# ── Application: health + git-ref deploys/rollback (v1.3) ───────────────────

@router.get("/{runtime_id}/health")
async def health(runtime_id: str, request: Request,
                 user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "GET", f"/runtimes/{runtime_id}/health")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="no health")
    return resp.json()


@router.get("/{runtime_id}/deploys")
async def deploys(runtime_id: str, request: Request,
                  user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "GET", f"/runtimes/{runtime_id}/deploys")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="no deploys")
    return resp.json()


async def _compute_body(request: Request, method: str, path: str, body: dict,
                        extra_headers: "dict | None" = None):
    token = request.headers.get("Authorization", "")
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            return await client.request(method, f"{COMPUTE_SERVICE_URL}{path}",
                                        headers={"Authorization": token, **(extra_headers or {})},
                                        json=body)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="compute service unavailable")


def _started_or_raise(resp, fallback: str):
    """Pass a deploy/rollback answer through: 202 with the deploy id (the work
    runs in compute after the response), or 200 for a caller that sent
    ``wait``. Anything else is compute's refusal."""
    if resp.status_code not in (200, 202):
        detail = fallback
        try: detail = resp.json().get("detail", detail)
        except Exception: pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return JSONResponse(status_code=resp.status_code, content=resp.json())


@router.post("/{runtime_id}/deploy", status_code=202)
async def deploy(runtime_id: str, request: Request,
                 user: CatalystUser = Depends(require_user)):
    body = await request.json()
    resp = await _compute_body(request, "POST", f"/runtimes/{runtime_id}/deploy", body,
                               origin_headers(request))
    return _started_or_raise(resp, "deploy failed")


@router.get("/{runtime_id}/deploys/{deploy_id}")
async def deploy_status(runtime_id: str, deploy_id: UUID, request: Request,
                        user: CatalystUser = Depends(require_user)):
    """One deploy attempt: status, current step, failure reason and log tail."""
    resp = await _compute(request, "GET", f"/runtimes/{runtime_id}/deploys/{deploy_id}")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="deploy not found")
    return resp.json()


@router.post("/{runtime_id}/rollback", status_code=202)
async def rollback(runtime_id: str, request: Request,
                   user: CatalystUser = Depends(require_user)):
    body = await request.json() if await request.body() else {}
    resp = await _compute_body(request, "POST", f"/runtimes/{runtime_id}/rollback", body,
                               origin_headers(request))
    return _started_or_raise(resp, "rollback failed")


# ── Application: who can open it (CAT-391) ──────────────────────────────────

@router.patch("/{runtime_id}/access")
async def update_access(runtime_id: UUID, request: Request,
                        user: CatalystUser = Depends(require_user)):
    """Change an application's access tier after creation. Compute decides who
    may (the owner or a super-admin; a Workspace admin to go public) from the
    caller's own token, which is all this route passes on. Its refusals keep
    their status and reason."""
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="a JSON body is required")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="a JSON object is required")
    resp = await _compute_body(request, "PATCH", f"/runtimes/{runtime_id}/access", body)
    if resp.status_code != 200:
        detail = "access change failed"
        try: detail = resp.json().get("detail", detail)
        except Exception: pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


@router.post("/{runtime_id}/transfer", status_code=202)
async def transfer(runtime_id: UUID, request: Request,
                   user: CatalystUser = Depends(require_user)):
    """Give an application to another Workspace member (CAT-399). Compute
    decides who may, from the caller's own token, and answers with a
    ``transfer_id`` to follow: stopping the application can take minutes."""
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="a JSON body is required")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="a JSON object is required")
    resp = await _compute_body(request, "POST", f"/runtimes/{runtime_id}/transfer", body)
    return _started_or_raise(resp, "transfer failed")


@router.get("/{runtime_id}/transfers/{transfer_id}")
async def transfer_status(runtime_id: UUID, transfer_id: UUID, request: Request,
                          user: CatalystUser = Depends(require_user)):
    """How a transfer is going, or how it ended."""
    resp = await _compute(request, "GET", f"/runtimes/{runtime_id}/transfers/{transfer_id}")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail=_reason(resp, "transfer not found"))
    return resp.json()


# ── Application: upgrade (Container version bump) + Longhorn snapshots (v1.3) ─

@router.post("/{runtime_id}/upgrade")
async def upgrade(runtime_id: str, request: Request,
                  user: CatalystUser = Depends(require_user)):
    body = await request.json() if await request.body() else {}
    resp = await _compute_body(request, "POST", f"/runtimes/{runtime_id}/upgrade", body)
    if resp.status_code != 200:
        detail = "upgrade failed"
        try: detail = resp.json().get("detail", detail)
        except Exception: pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


@router.get("/{runtime_id}/snapshots")
async def snapshots(runtime_id: str, request: Request,
                    user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "GET", f"/runtimes/{runtime_id}/snapshots")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="snapshots unavailable")
    return resp.json()


@router.post("/{runtime_id}/snapshot")
async def snapshot(runtime_id: str, request: Request,
                   user: CatalystUser = Depends(require_user)):
    body = await request.json() if await request.body() else {}
    resp = await _compute_body(request, "POST", f"/runtimes/{runtime_id}/snapshot", body)
    if resp.status_code != 200:
        detail = "snapshot failed"
        try: detail = resp.json().get("detail", detail)
        except Exception: pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


# ── Agent invocation choke point (v1.4) ─────────────────────────────────────

async def _agent(request: Request, method: str, path: str, body=None):
    token = request.headers.get("Authorization", "")
    try:
        async with httpx.AsyncClient(timeout=600) as client:
            return await client.request(method, f"{COMPUTE_SERVICE_URL}{path}",
                                        headers={"Authorization": token},
                                        json=body if body is not None else None)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="compute service unavailable")


@router.post("/{runtime_id}/invoke")
async def agent_invoke(runtime_id: str, request: Request,
                       user: CatalystUser = Depends(require_user)):
    body = await request.json() if await request.body() else {}
    resp = await _agent(request, "POST", f"/agents/{runtime_id}/invoke", body)
    if resp.status_code != 200:
        detail = "invoke failed"
        try: detail = resp.json().get("detail", detail)
        except Exception: pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


@router.post("/{runtime_id}/chat")
async def agent_chat(runtime_id: str, request: Request,
                     user: CatalystUser = Depends(require_user)):
    body = await request.json() if await request.body() else {}
    resp = await _agent(request, "POST", f"/agents/{runtime_id}/chat", body)
    if resp.status_code != 200:
        detail = "chat failed"
        try: detail = resp.json().get("detail", detail)
        except Exception: pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


@router.get("/{runtime_id}/runs")
async def agent_runs(runtime_id: str, request: Request,
                     user: CatalystUser = Depends(require_user)):
    resp = await _agent(request, "GET", f"/agents/{runtime_id}/runs")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="runs unavailable")
    return resp.json()
