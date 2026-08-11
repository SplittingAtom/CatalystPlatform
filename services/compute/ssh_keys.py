"""Workspace SSH key management — ``/me/ssh-keys``.

Users register SSH public keys here; the provisioner writes them into the
``authorized_keys`` of every development Runtime they own (on the READY
transition, and immediately after any change here so revocation reaches
running pods without a restart).

Distinct from the BFF's Forgejo git keys (``/me/ssh-keys`` on the BFF is
proxied at ``/me/workspace-ssh-keys``) — these never reach the forge.
"""

from __future__ import annotations

import asyncio
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from api.middleware.auth import get_current_user
from api.routes.workspaces import (
    get_provisioner,
    get_repository,
    require_workspaces_enabled,
)
from core.compute.repository import DuplicateSshKeyError
from core.compute.ssh_keys import fingerprint_sha256, parse_public_key
from models.auth import CurrentUser

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/me/ssh-keys", tags=["ssh-keys"])


class SshKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    public_key: str = Field(min_length=1, max_length=16 * 1024)


def _fire_user_resync(user_id: UUID) -> None:
    """Push the new key set to the user's running Runtimes, off-request.

    Fail-soft: a sync problem must never fail the CRUD call that triggered
    it — the READY-transition resync will repair state on the next start.
    """
    async def _run() -> None:
        try:
            synced = await get_provisioner().sync_ssh_keys_for_user(user_id)
            if synced:
                logger.info("resynced SSH keys to %d runtime(s) for user %s",
                            synced, user_id)
        except Exception:
            logger.warning("ssh key resync for user %s failed", user_id,
                           exc_info=True)

    asyncio.create_task(_run())


def _serialize(row: dict) -> dict:
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "public_key": row["public_key"],
        "fingerprint": row["fingerprint"],
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
    }


@router.get("")
async def list_keys(user: CurrentUser = Depends(get_current_user),
                    _: None = Depends(require_workspaces_enabled)):
    rows = await run_in_threadpool(get_repository().list_ssh_keys, user.id)
    return [_serialize(r) for r in rows]


@router.post("", status_code=201)
async def add_key(payload: SshKeyIn,
                  user: CurrentUser = Depends(get_current_user),
                  _: None = Depends(require_workspaces_enabled)):
    try:
        parsed = parse_public_key(payload.public_key)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    fingerprint = fingerprint_sha256(parsed.blob)
    try:
        row = await run_in_threadpool(
            lambda: get_repository().create_ssh_key(
                user_id=user.id,
                name=payload.name.strip(),
                public_key=parsed.normalized,
                fingerprint=fingerprint,
            ))
    except DuplicateSshKeyError:
        raise HTTPException(
            status_code=409,
            detail=f"this key is already registered ({fingerprint})")
    _fire_user_resync(user.id)
    return _serialize(row)


@router.delete("/{key_id}", status_code=204)
async def delete_key(key_id: UUID,
                     user: CurrentUser = Depends(get_current_user),
                     _: None = Depends(require_workspaces_enabled)):
    deleted = await run_in_threadpool(
        get_repository().delete_ssh_key, key_id, user.id)
    if not deleted:
        raise HTTPException(status_code=404, detail="key not found")
    _fire_user_resync(user.id)
