"""PV artifact source for Model Serving (spec fb278c86 D7).

Lets the Deploy Model wizard browse a RUNNING Development Runtime's working
volume and lets the serving control plane fetch the picked artifact — the
"train in a notebook, deploy without a git push" path.

Constraints enforced here (the spec's exact words):
  * fixed argv arrays, NEVER a shell
  * owner-only (not even workspace admins)
  * running-only
  * 1 GB fetch cap
The serving control plane emits the ``serving.artifact.fetched_from_runtime``
audit event after a successful fetch.
"""

from __future__ import annotations

import logging
import posixpath
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from api.middleware.auth import get_current_user
from api.routes.workspaces import get_repository, require_workspaces_enabled
from models.auth import CurrentUser
from services.compute.runtime_rows import hidden_from_members

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/runtimes", tags=["runtime-pv-files"])

PV_ROOT = "/home/workspace"
MAX_ARCHIVE_BYTES = 1024 * 1024 * 1024  # 1 GB (D7)


def _resolve_path(path: str) -> str:
    """Normalize a caller path under the PV root. Rejects escapes."""
    candidate = posixpath.normpath(
        posixpath.join(PV_ROOT, (path or "").lstrip("/")))
    if candidate != PV_ROOT and not candidate.startswith(PV_ROOT + "/"):
        raise HTTPException(status_code=400, detail="path escapes the workspace volume")
    return candidate


async def _owned_running_workspace(runtime_id: UUID, user: CurrentUser):
    ws = await run_in_threadpool(get_repository().get_workspace, runtime_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="runtime not found")
    if ws.owner_id != user.id:
        if hidden_from_members(ws) and not getattr(user, "is_super_admin", False):
            raise HTTPException(status_code=404, detail="runtime not found")
        # Owner-ONLY by design (D7) — no admin bypass: this surface reads a
        # user's private working volume.
        raise HTTPException(status_code=403, detail="not your runtime")
    if str(getattr(ws.status, "value", ws.status)) != "ready":
        raise HTTPException(
            status_code=409, detail="runtime must be running to browse its volume")
    return ws


async def _exec(ws, argv: list[str]) -> str:
    from core.compute.k8s_client import get_k8s_client
    try:
        return await get_k8s_client().exec_in_workspace(ws.namespace, ws.slug, argv)
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.get("/{runtime_id}/pv-files")
async def list_pv_files(
    runtime_id: UUID, path: str = "",
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Directory listing on the runtime's PV (argv-only: GNU find)."""
    ws = await _owned_running_workspace(runtime_id, user)
    resolved = _resolve_path(path)
    out = await _exec(ws, [
        "find", resolved, "-maxdepth", "1", "-mindepth", "1",
        "-printf", "%y\t%s\t%f\n",
    ])
    entries = []
    for line in (out or "").splitlines():
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        ftype, size, name = parts
        if name.startswith(".") and name not in (".",):
            continue  # hide dotfiles — model artifacts don't live there
        entries.append({
            "name": name,
            "type": "dir" if ftype == "d" else "file",
            "size": int(size) if size.isdigit() else 0,
        })
    entries.sort(key=lambda e: (0 if e["type"] == "dir" else 1, e["name"].lower()))
    return {"path": resolved.removeprefix(PV_ROOT).lstrip("/") or "", "entries": entries}


@router.get("/{runtime_id}/pv-files/archive")
async def fetch_pv_artifact(
    runtime_id: UUID, path: str,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Fetch one artifact from the PV, base64-transported over the exec
    channel (binary-safe without a shell). Directories: pick a file — MLflow
    model DIRECTORIES are tarred client-side by the wizard's convention of
    saving `.tar.gz`, or served as bare boosters."""
    ws = await _owned_running_workspace(runtime_id, user)
    resolved = _resolve_path(path)

    size_out = (await _exec(ws, ["stat", "-c", "%s", resolved])).strip()
    if not size_out.isdigit():
        raise HTTPException(status_code=404, detail=f"no file at {path!r}")
    size = int(size_out)
    if size > MAX_ARCHIVE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"artifact is {size} bytes — the PV deploy source caps at 1 GB")
    if size == 0:
        raise HTTPException(status_code=400, detail="file is empty")

    encoded = await _exec(ws, ["base64", resolved])
    import base64
    try:
        payload = base64.b64decode(encoded)
    except Exception:
        raise HTTPException(status_code=502, detail="artifact transfer corrupted")
    if len(payload) != size:
        raise HTTPException(
            status_code=502,
            detail=f"artifact transfer incomplete ({len(payload)}/{size} bytes)")
    return Response(
        content=payload, media_type="application/octet-stream",
        headers={"X-Artifact-Size": str(size)})
