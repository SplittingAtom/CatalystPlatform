"""Containers of model deployments, managed by the serving service (CAT-399).

Who may promote, roll back or delete a model deployment is decided once, in
serving. Its container used to be removed with the credential of whoever asked,
which compute refuses when that is not the container's owner: a Workspace
admin's rollback or delete would have left the old container running. So
serving, after its own decision, asks here with the service token the two
already share.

Only Runtimes of type ``model`` can be reached this way. They run a frozen
artifact and hold no credential of anyone's.
"""

from __future__ import annotations

import hmac
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from api.routes import workspaces as ws_routes
from core.compute.config import get_compute_settings

logger = logging.getLogger(__name__)


def require_serving(x_internal_token: str = Header(default="")) -> None:
    expected = get_compute_settings().serving_internal_token
    if not expected:
        raise HTTPException(status_code=503, detail="internal token not configured")
    if not hmac.compare_digest(x_internal_token.encode(), expected.encode()):
        raise HTTPException(status_code=403, detail="invalid internal token")


# ``/internal/serving`` is public at the AuthMiddleware layer; the token check
# above is the guard, as in services/serving/internal_api.py.
router = APIRouter(prefix="/internal/serving/model-runtimes", tags=["serving-internal"],
                   dependencies=[Depends(require_serving)])


async def _model_runtime(runtime_id: UUID):
    ws = await run_in_threadpool(ws_routes.get_repository().get_workspace, runtime_id)
    if ws is None or str(getattr(ws.type, "value", ws.type)) != "model":
        raise HTTPException(status_code=404, detail="no such model container")
    return ws


@router.delete("/{runtime_id}", status_code=204)
async def remove_model_runtime(runtime_id: UUID, actor_id: UUID):
    """Tear the container down and drop its namespace and row at once: there is
    no volume to keep. The row goes only when the namespace is gone too."""
    from core.compute.k8s_client import get_k8s_client

    ws = await _model_runtime(runtime_id)
    if str(getattr(ws.status, "value", ws.status)) != "terminated":
        try:
            await ws_routes.get_provisioner().delete_workspace(runtime_id, actor_id)
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
    await get_k8s_client().delete_namespace(ws.namespace)
    ws_routes.get_repository().delete_workspace_row(ws.id)


class OwnerChange(BaseModel):
    model_config = {"extra": "forbid"}

    owner_id: UUID


@router.put("/{runtime_id}/owner", status_code=204)
async def set_model_runtime_owner(runtime_id: UUID, body: OwnerChange):
    """The container belongs to whoever owns the deployment."""
    await _model_runtime(runtime_id)
    await run_in_threadpool(
        ws_routes.get_repository().set_model_runtime_owner, runtime_id, body.owner_id)
