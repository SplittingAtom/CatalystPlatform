"""Agent memory files (spec fc2ee8af D11, ticket acdd983d) — ``/agents/memory``.

Record = ``memory_files`` rows (compute schema, per user × workspace) + bodies in
MinIO (bucket ``AGENTS_MEMORY_BUCKET``). Reads/writes here come from the UI
editor; the agent's ``remember`` tool lands in :func:`remember_note` from the
turn relay. Every write passes :mod:`core.compute.agent_memory` (index cap →
422 with the user-facing message) and, when the owner's pod is awake, is pushed
to its ``/home/workspace/.pi/memory`` right away; a hibernated pod gets the
files from the materializer at its next wake.
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import replace
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field

from api.middleware.auth import get_current_user
from api.routes.workspaces import require_workspaces_enabled
from core.compute import agent_memory as mem
from core.compute.agent_blobs import BlobConfig, BlobStore
from models.agents import MemoryFile, Principal, Scope
from models.auth import CurrentUser
from services.compute.agent_definitions_routes import _require_member, _scope

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/agents/memory", tags=["agents-memory"])
MEMORY_BUCKET = os.getenv("AGENTS_MEMORY_BUCKET", "agents-memory")
_store: "BlobStore | None | bool" = None


def _record():
    from services.compute.agents import get_agents_repository
    return get_agents_repository()


def get_memory_store() -> "BlobStore | None":
    global _store
    if _store is None:
        cfg = BlobConfig.from_env()
        if cfg is None:
            logger.warning("agents memory store disabled: no S3/MinIO credentials in the environment")
            _store = False
        else:
            _store = BlobStore(replace(cfg, bucket=MEMORY_BUCKET))
    return _store or None


def _key(scope: Scope, path: str) -> str:
    return f"{scope.workspace_ref}/{scope.principal.id}/{path}"


def load_memory(record, store: Optional[BlobStore], scope: Scope) -> list[mem.MemoryEntry]:
    """Every memory file of the principal with its body (missing blobs are skipped, logged)."""
    if store is None:
        return []
    out: list[mem.MemoryEntry] = []
    for row in record.list_memory_files(scope):
        try:
            out.append(mem.MemoryEntry(row.path, store.get(row.body_ref).decode("utf-8", "replace")))
        except Exception as e:
            logger.warning("memory file %s unreadable (%s): %s", row.path, row.body_ref, e)
    return mem.bounded(out)


def _read(record, store: BlobStore, scope: Scope, path: str) -> Optional[str]:
    row = record.get_memory_file(scope, path)
    if row is None:
        return None
    return store.get(row.body_ref).decode("utf-8", "replace")


def write_memory_file(record, store: BlobStore, scope: Scope, path: str, content: str, *, updated_by: str) -> MemoryFile:
    """Validate, upload, index. Raises MemoryValidationError (→ 422) or BlobStoreError."""
    path = mem.validate_path(path)
    content = mem.validate_content(path, content)
    body = content.encode("utf-8")
    ref = store.put(_key(scope, path), body, content_type="text/markdown; charset=utf-8")
    return record.upsert_memory_file(scope, path=path, body_ref=ref, size_bytes=len(body), updated_by=updated_by)


def remember_note(record, store: BlobStore, scope: Scope, type_: str, title: str, body: str) -> tuple[MemoryFile, MemoryFile]:
    """The agent's remember tool: append to the index (cap enforced) + write/extend the topic file."""
    index_text = _read(record, store, scope, mem.INDEX_PATH) or ""
    path = mem.topic_path(*mem.validate_note(type_, title, body)[:2])
    existing = _read(record, store, scope, path)
    index, topic = mem.remember(index_text, type_, title, body, existing_topic=existing)
    topic_row = write_memory_file(record, store, scope, topic.path, topic.content, updated_by="agent")
    index_row = write_memory_file(record, store, scope, index.path, index.content, updated_by="agent")
    return index_row, topic_row


async def push_memory_to_pod(record, store: Optional[BlobStore], scope: Scope, principal_tag: str) -> bool:
    """Best-effort: an awake pod gets the files now (hibernated pods wait for the wake materializer)."""
    try:
        from core.compute import agent_sessions as sess
        from core.compute.agent_pods import find_agent_runtime
        from services.compute.agents import _http_client, get_repository
        ws = find_agent_runtime(get_repository(), scope.principal.id, scope.workspace_ref, principal_tag)
        if ws is None or getattr(ws.status, "value", ws.status) not in ("ready", "running"):
            return False
        files = await asyncio.to_thread(load_memory, record, store, scope)
        async with _http_client() as client:
            await sess.pod_request(client, "POST", f"{sess.pod_base_url(ws)}/memory",
                                   json_body={"memory": [{"path": f.path, "content": f.content} for f in files]})
        return True
    except Exception as e:
        logger.warning("memory not pushed to the pod for %s/%s: %s", scope.workspace_ref, scope.principal.id, e)
        return False


class MemoryIn(BaseModel):
    model_config = {"extra": "forbid"}
    content: str = Field(..., max_length=mem.MAX_FILE_BYTES * 2)


def _view(row: MemoryFile, content: Optional[str]) -> dict[str, Any]:
    return {"path": row.path, "version": row.version, "size_bytes": row.size_bytes, "updated_by": row.updated_by,
            "updated_at": row.updated_at.isoformat(), "content": content}


def _store_or_503() -> BlobStore:
    store = get_memory_store()
    if store is None:
        raise HTTPException(status_code=503, detail="memory storage is unavailable (no object store configured)")
    return store


@router.get("")
async def list_memory(workspace_ref: str, user: CurrentUser = Depends(get_current_user), _: None = Depends(require_workspaces_enabled)):
    scope = _scope(workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    store = _store_or_503()
    record = _record()
    rows = await asyncio.to_thread(record.list_memory_files, scope)
    files = await asyncio.to_thread(load_memory, record, store, scope)
    bodies = {f.path: f.content for f in files}
    return {"workspace_ref": scope.workspace_ref, "index_path": mem.INDEX_PATH, "max_index_lines": mem.MAX_INDEX_LINES,
            "files": [_view(r, bodies.get(r.path)) for r in rows]}


@router.put("/{path:path}")
async def put_memory(path: str, body: MemoryIn, workspace_ref: str, user: CurrentUser = Depends(get_current_user),
                     _: None = Depends(require_workspaces_enabled)):
    scope = _scope(workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    store = _store_or_503()
    record = _record()
    try:
        row = await asyncio.to_thread(write_memory_file, record, store, scope, path, body.content, updated_by="user")
    except mem.MemoryValidationError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        logger.error("memory write failed for %s/%s %s: %s", scope.workspace_ref, user.id, path, e)
        raise HTTPException(status_code=502, detail="memory file could not be stored")
    pushed = await push_memory_to_pod(record, store, scope, getattr(user, "email", None) or str(user.id))
    return {**_view(row, body.content), "pushed_to_pod": pushed}
