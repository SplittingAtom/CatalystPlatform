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
from core.compute.agents_repository import VersionConflict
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


class MemoryStoreError(RuntimeError):
    """The record could not be read completely; callers must NOT treat a partial set as the truth."""


def load_memory(record, store: Optional[BlobStore], scope: Scope) -> list[mem.MemoryEntry]:
    """Every memory file of the principal with its body. Raises MemoryStoreError when the store is
    unavailable or any body is unreadable, so a blip never turns into an empty set that would prune the PV."""
    if store is None:
        raise MemoryStoreError("memory storage is unavailable (no object store configured)")
    out: list[mem.MemoryEntry] = []
    for row in record.list_memory_files(scope):
        try:
            out.append(mem.MemoryEntry(row.path, store.get(row.body_ref).decode("utf-8", "replace")))
        except Exception as e:
            raise MemoryStoreError(f"memory file {row.path} unreadable ({e.__class__.__name__})") from e
    return mem.bounded(out)


def _read(record, store: BlobStore, scope: Scope, path: str) -> Optional[str]:
    row = record.get_memory_file(scope, path)
    if row is None:
        return None
    return store.get(row.body_ref).decode("utf-8", "replace")


def write_memory_file(record, store: BlobStore, scope: Scope, path: str, content: str, *, updated_by: str,
                      expected_version: Optional[int] = None) -> MemoryFile:
    """Validate, upload (a versioned object key, so a refused row update never clobbers the live body),
    index. Raises MemoryValidationError (→ 422), VersionConflict (→ 409) or BlobStoreError."""
    path = mem.validate_path(path)
    content = mem.validate_content(path, content)
    current = record.get_memory_file(scope, path)
    if current is None and path != mem.INDEX_PATH and len(record.list_memory_files(scope)) >= mem.MAX_FILES:
        raise mem.MemoryValidationError(f"at most {mem.MAX_FILES} memory files; remove a topic first")
    body = content.encode("utf-8")
    next_version = (current.version + 1) if current else 1
    ref = store.put(f"{_key(scope, path)}/v{next_version}.md", body, content_type="text/markdown; charset=utf-8")
    return record.upsert_memory_file(scope, path=path, body_ref=ref, size_bytes=len(body), updated_by=updated_by,
                                     expected_version=expected_version)


REMEMBER_RETRIES = 3


def remember_note(record, store: BlobStore, scope: Scope, type_: str, title: str, body: str) -> tuple[MemoryFile, MemoryFile]:
    """The agent's remember tool: append to the index (cap enforced) + write/extend the topic file.
    The index write is compare-and-swap on its version and retried, so concurrent notes never lose a line."""
    type_, title, body = mem.validate_note(type_, title, body)
    path = mem.topic_path(type_, title)
    for attempt in range(REMEMBER_RETRIES):
        index_row = record.get_memory_file(scope, mem.INDEX_PATH)
        index_text = (store.get(index_row.body_ref).decode("utf-8", "replace") if index_row else "")
        topic_row = record.get_memory_file(scope, path)
        existing = store.get(topic_row.body_ref).decode("utf-8", "replace") if topic_row else None
        index, topic = mem.remember(index_text, type_, title, body, existing_topic=existing)
        try:
            new_topic = write_memory_file(record, store, scope, topic.path, topic.content, updated_by="agent",
                                          expected_version=topic_row.version if topic_row else 0)
            new_index = write_memory_file(record, store, scope, index.path, index.content, updated_by="agent",
                                          expected_version=index_row.version if index_row else 0)
            return new_index, new_topic
        except VersionConflict:
            if attempt == REMEMBER_RETRIES - 1:
                raise
    raise VersionConflict("memory index kept changing")  # pragma: no cover


async def push_memory_to_pod(record, store: Optional[BlobStore], scope: Scope, principal_tag: str) -> bool:
    """Best-effort: an awake pod gets the files now (hibernated pods wait for the wake materializer)."""
    try:
        from core.compute import agent_sessions as sess
        from core.compute.agent_pods import find_agent_runtime
        from services.compute.agents import _http_client, get_repository
        ws = find_agent_runtime(get_repository(), scope.principal.id, scope.workspace_ref, principal_tag)
        if ws is None or getattr(ws.status, "value", ws.status) not in ("ready", "running"):
            return False
        files = await asyncio.to_thread(load_memory, record, store, scope)  # MemoryStoreError → no push (never a partial set)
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
    # the version the editor loaded (0 = creating); a mismatch is a 409 so nobody overwrites blind
    expected_version: Optional[int] = Field(default=None, ge=0)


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
    try:
        files = await asyncio.to_thread(load_memory, record, store, scope)
    except MemoryStoreError as e:
        raise HTTPException(status_code=503, detail=str(e))
    bodies = {f.path: f.content for f in files}
    return {"workspace_ref": scope.workspace_ref, "index_path": mem.INDEX_PATH, "max_index_lines": mem.MAX_INDEX_LINES,
            "max_files": mem.MAX_FILES, "files": [_view(r, bodies.get(r.path)) for r in rows]}


@router.put("/{path:path}")
async def put_memory(path: str, body: MemoryIn, workspace_ref: str, user: CurrentUser = Depends(get_current_user),
                     _: None = Depends(require_workspaces_enabled)):
    scope = _scope(workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    store = _store_or_503()
    record = _record()
    try:
        row = await asyncio.to_thread(write_memory_file, record, store, scope, path, body.content, updated_by="user",
                                      expected_version=body.expected_version)
    except mem.MemoryValidationError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except VersionConflict as e:
        raise HTTPException(status_code=409, detail=f"{e}; reload and apply your change again")
    except Exception as e:
        logger.error("memory write failed for %s/%s %s: %s", scope.workspace_ref, user.id, path, e)
        raise HTTPException(status_code=502, detail="memory file could not be stored")
    pushed = await push_memory_to_pod(record, store, scope, getattr(user, "email", None) or str(user.id))
    return {**_view(row, body.content), "pushed_to_pod": pushed}
