"""Platform-mediated Agent invocation — the SINGLE choke point (spec D14/D15/D16).

Clients never talk to an agent directly. Every invoke/chat goes through here,
which: authenticates (GBAC), enforces the token quota + run guards (D15), WAKES
a hibernated agent (wake-on-invoke), proxies to the agent's Foundry Agent
Protocol port over the internal ClusterIP Service, records the run in
``agent_runs`` (retained indefinitely, D16) + a MinIO transcript, and emits
``agent.run.*`` events. Token accounting stays on the DB path (D19) — never TSDB.
"""

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Optional
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from core.compute.agent_freeze import refuse_new_agent_work
from core.compute.agent_skills import enabled_skill_slugs
from core.compute import agent_sessions as sess
from core.compute import agent_approvals as approvals
from core.compute.agent_blobs import BlobConfig, BlobStore
from core.compute.agent_record import SessionRecorder, fork_session, to_pi_history
from core.compute.agents_repository import AgentsRepository
from models.agents import Principal, Scope

from api.middleware.auth import get_current_user
from api.routes.workspaces import (get_provisioner, get_repository,
                                    require_workspaces_enabled)
from models.auth import CurrentUser
from models.compute import WorkspaceStatus

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/agents", tags=["agents"])

RUN_WALL_CLOCK_S = 1800          # 30-min per-run guard (D15)
MAX_CONCURRENT = 1               # 1 concurrent run + queue
QUEUE_DEPTH = 10
WAKE_TIMEOUT_S = 90
TURN_TIMEOUT = httpx.Timeout(RUN_WALL_CLOCK_S, connect=sess.CONNECT_TIMEOUT_S)
_transport: "httpx.AsyncBaseTransport | None" = None  # tests inject a MockTransport


def _http_client(timeout: httpx.Timeout = TURN_TIMEOUT) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, transport=_transport)


_agents_repo: "AgentsRepository | None" = None
_blob_store: "BlobStore | None | bool" = None
_approval_config: "approvals.ApprovalConfig | None" = None


def get_approval_config() -> approvals.ApprovalConfig:
    """HMAC key + TTL from Helm/env; a missing key is a hard configuration error (D9 integrity)."""
    global _approval_config
    if _approval_config is None:
        try:
            _approval_config = approvals.ApprovalConfig.from_env()
        except approvals.ApprovalConfigError as e:
            raise HTTPException(status_code=500, detail=str(e))
    return _approval_config


def get_agents_repository() -> AgentsRepository:
    """Process-wide record repository (compute schema; pool search_path = compute,public)."""
    global _agents_repo
    if _agents_repo is None:
        from config.settings import get_app_db_uri
        uri = get_app_db_uri()
        if not uri:
            raise HTTPException(status_code=500, detail="Application database not configured")
        _agents_repo = AgentsRepository(uri)
    return _agents_repo


def get_blob_store() -> "BlobStore | None":
    """MinIO blob store for large payloads; None (logged once) when S3 is not configured."""
    global _blob_store
    if _blob_store is None:
        cfg = BlobConfig.from_env()
        if cfg is None:
            logger.warning("agents blob store disabled: no S3/MinIO credentials in the environment")
            _blob_store = False
        else:
            _blob_store = BlobStore(cfg)
    return _blob_store or None


_artifact_store: "BlobStore | None | bool" = None
ARTIFACTS_BUCKET = os.getenv("AGENTS_ARTIFACTS_BUCKET", "agents-artifacts")
ARTIFACTS_RETENTION_DAYS = int(os.getenv("AGENTS_ARTIFACTS_RETENTION_DAYS", "3650"))  # artifacts outlive tool-output blobs
ARTIFACT_KINDS = ("html", "svg", "code", "markdown")
ARTIFACT_MAX_BYTES = int(os.getenv("AGENTS_ARTIFACT_MAX_BYTES", str(2_000_000)))
ARTIFACT_MAX_TITLE = 200
# When the store is unavailable the body stays in the row, but never beyond this size.
ARTIFACT_INLINE_MAX_BYTES = int(os.getenv("AGENTS_ARTIFACT_INLINE_MAX_BYTES", str(256_000)))
# kind → (object suffix, stored media type). Served back by the API as text/plain regardless.
ARTIFACT_MEDIA = {"html": (".html", "text/html; charset=utf-8"), "svg": (".svg", "image/svg+xml"),
                  "markdown": (".md", "text/markdown; charset=utf-8"), "code": (".txt", "text/plain; charset=utf-8")}


def get_artifact_store() -> "BlobStore | None":
    """MinIO store for artifacts (D10): same credentials as the blob store, its own bucket."""
    global _artifact_store
    if _artifact_store is None:
        cfg = BlobConfig.from_env()
        if cfg is None:
            logger.warning("agents artifact store disabled: no S3/MinIO credentials in the environment")
            _artifact_store = False
        else:
            from dataclasses import replace
            _artifact_store = BlobStore(replace(cfg, bucket=ARTIFACTS_BUCKET, retention_days=ARTIFACTS_RETENTION_DAYS))
    return _artifact_store or None


def _valid_artifact(payload: dict) -> Optional[dict]:
    """The pod's artifact event, validated server-side (kind, title, size recomputed); None if unusable."""
    content, kind, title = payload.get("content"), payload.get("kind"), payload.get("title")
    if not isinstance(content, str) or not content or kind not in ARTIFACT_KINDS:
        return None
    if not isinstance(title, str) or not title.strip() or len(title) > ARTIFACT_MAX_TITLE:
        return None
    size = len(content.encode("utf-8"))
    if size > ARTIFACT_MAX_BYTES:
        return None
    language = payload.get("language")
    return {"tool_call_id": payload.get("tool_call_id"), "kind": kind, "title": title.strip(), "bytes": size,
            "language": language if isinstance(language, str) and language else None, "content": content}


async def _store_artifact(sid: UUID, art: dict) -> tuple[UUID, Optional[str], dict]:
    """Upload the body to MinIO under the session. Returns (message_id, blob_ref, payload-for-the-record):
    with a reference the row holds metadata only; without one the body stays inline, capped."""
    message_id = uuid4()
    store = get_artifact_store()
    content: str = art["content"]
    if store is not None:
        suffix, media = ARTIFACT_MEDIA.get(art["kind"], (".txt", "text/plain; charset=utf-8"))
        try:
            ref = await asyncio.to_thread(store.put, f"{sid}/{message_id}{suffix}", content.encode("utf-8"), content_type=media)
            return message_id, ref, art
        except Exception as e:  # fall through to the bounded inline copy rather than lose it
            logger.error("artifact upload failed for session %s: %s", sid, e)
    if art["bytes"] > ARTIFACT_INLINE_MAX_BYTES:
        return message_id, None, {**art, "content": content.encode("utf-8")[:ARTIFACT_INLINE_MAX_BYTES].decode("utf-8", "ignore"),
                                  "truncated": True, "storage": "unavailable"}
    return message_id, None, {**art, "storage": "inline"}


def _own_agent_or_403(agent_id: UUID, user: CurrentUser):
    """Session routes run on the caller's OWN pod (D2: one pod per user and
    workspace); workspace members never reach another user's pod."""
    ws = _agent_or_403(agent_id, user)
    if ws.owner_id != user.id and not getattr(user, "is_super_admin", False):
        raise HTTPException(status_code=403, detail="sessions run only on your own agent pod")
    return ws


def _session_on_agent_or_404(record, scope: Scope, ws, session_id: UUID):
    row = record.get_session(scope, session_id)
    if row is None or (row.runtime_id is not None and row.runtime_id != ws.id):
        raise HTTPException(status_code=404, detail="session not found")
    return row


def _scope_for(ws, user: CurrentUser) -> Scope:
    """Tenancy of a request: the agent pod's Workspace + the caller as principal."""
    workspace_ref = getattr(ws, "workspace_ref", None) or ((ws.project_ref or "").split("/", 1)[0] or None)
    if not workspace_ref:
        raise HTTPException(status_code=409, detail="agent has no Workspace scope (workspace_ref/project_ref)")
    return Scope(workspace_ref=workspace_ref, principal=Principal(user_id=user.id))


def _agent_or_403(agent_id: UUID, user: CurrentUser):
    repo = get_repository()
    ws = repo.get_workspace(agent_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="agent not found")
    if getattr(ws.type, "value", ws.type) != "agent":
        raise HTTPException(status_code=409, detail="not an Agent Runtime")
    if getattr(user, "is_super_admin", False) or ws.owner_id == user.id:
        return ws
    visible = {w.id for w in repo.list_workspaces_for_user(user.id, include_terminated=True)}
    if ws.id in visible:
        return ws
    raise HTTPException(status_code=403, detail="not a member of this agent's workspace")


async def _wake(ws, owner_id, reason: str = "invocation"):
    """Wake-on-invoke (D14 / fc2ee8af): start a hibernated agent, poll until
    ready, emit ``agent.runtime.woke``. Raises 503 when it cannot."""
    from core.compute.agent_wake import AgentWakeError, wake_agent

    try:
        result = await wake_agent(get_repository(), get_provisioner(), ws, owner_id,
                                  timeout_s=WAKE_TIMEOUT_S, reason=reason)
    except AgentWakeError as e:
        logger.warning("agent wake failed: %s", e)
        raise HTTPException(status_code=503, detail=str(e)) from e
    return result.workspace


async def _proxy(ws, path: str, body: dict) -> httpx.Response:
    from core.compute import names

    # The workspace ClusterIP Service exposes port 80 -> the pod's protocol_port.
    svc = names.workspace_app_name(ws.slug)
    url = f"http://{svc}.{ws.namespace}.svc.cluster.local:80{path}"
    # Fail fast on connect (10s); allow a long read for the 30-min run guard.
    timeout = httpx.Timeout(RUN_WALL_CLOCK_S, connect=10.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        return await client.post(url, json=body)


def _upload_transcript(run_id: str, payload: dict) -> "str | None":
    """Best-effort transcript upload to MinIO (D16, 30-day lifecycle managed on
    the bucket). Returns the object key or None."""
    endpoint = os.getenv("MINIO_ENDPOINT") or os.getenv("S3_ENDPOINT")
    access = os.getenv("MINIO_ACCESS_KEY") or os.getenv("S3_ACCESS_KEY")
    secret = os.getenv("MINIO_SECRET_KEY") or os.getenv("S3_SECRET_KEY")
    bucket = os.getenv("FOUNDRY_TRANSCRIPT_BUCKET", "foundry-transcripts")
    if not (endpoint and access and secret):
        return None
    try:
        import boto3  # type: ignore
        from botocore.config import Config  # type: ignore

        # MinIO requires PATH-style addressing (bucket in the path, not the host).
        s3 = boto3.client("s3", endpoint_url=endpoint,
                          aws_access_key_id=access, aws_secret_access_key=secret,
                          region_name=os.getenv("S3_REGION", "us-east-1"),
                          config=Config(s3={"addressing_style": "path"}))
        try:
            s3.head_bucket(Bucket=bucket)
        except Exception:
            s3.create_bucket(Bucket=bucket)
            # 30-day transcript lifecycle (D16). Best-effort.
            try:
                s3.put_bucket_lifecycle_configuration(
                    Bucket=bucket,
                    LifecycleConfiguration={"Rules": [{
                        "ID": "expire-transcripts", "Status": "Enabled",
                        "Filter": {"Prefix": "transcripts/"},
                        "Expiration": {"Days": 30}}]})
            except Exception:
                pass
        key = f"transcripts/{run_id}.json"
        s3.put_object(Bucket=bucket, Key=key,
                      Body=json.dumps(payload, default=str).encode(),
                      ContentType="application/json")
        return key
    except Exception as e:
        logger.debug("transcript upload failed: %s", e)
        return None


def _emit_runtime_event(verb: str, ws, data: dict):
    try:
        from core.event_publishers import publish_agent_runtime_event
        publish_agent_runtime_event(verb, ws.slug, ws.id, data=data)
    except Exception as e:  # events are best-effort
        logger.warning("agent.runtime.%s event not published: %s", verb, e)


def _emit_tool_event(verb: str, ws, data: dict):
    try:
        from core.event_publishers import publish_agent_tool_event
        publish_agent_tool_event(verb, ws.slug, ws.id, data=data)
    except Exception as e:
        logger.warning("agent.tool.%s event not published: %s", verb, e)


def _emit(event: str, ws, run_id, data: dict):
    try:
        from core.event_publishers import publish_runtime_event
        publish_runtime_event(
            event.replace("agent.run.", "run_"), ws.slug, ws.id, runtime=ws,
            runtime_type="agent",
            data={"run_id": str(run_id), "event": event, **data})
    except Exception:
        pass


async def _run(agent_id: UUID, kind: str, path: str, body: dict, user: CurrentUser):
    repo = get_repository()
    ws = _agent_or_403(agent_id, user)

    # Run guards (D15): concurrency + bounded queue.
    active = repo.count_active_agent_runs(ws.id)
    if active >= MAX_CONCURRENT + QUEUE_DEPTH:
        raise HTTPException(status_code=429, detail="agent queue full — try again shortly")

    # Monthly token quota (D15) — off unless set; loud 429 when exceeded.
    quota = getattr(ws, "token_quota_monthly", None)
    if quota:
        used = repo.agent_month_tokens(ws.id)
        if used >= quota:
            _emit("agent.budget.exceeded", ws, "-", {"used": used, "quota": quota})
            raise HTTPException(
                status_code=429,
                detail=f"monthly token quota exceeded ({used} of {quota} tokens).")

    from core.compute.metrics import (AGENT_ACTIVE_RUNS, AGENT_INVOCATIONS_TOTAL,
                                       AGENT_RUN_DURATION_SECONDS)

    run_id = repo.create_agent_run(ws.id, ws.slug, user.id, kind)
    _emit("agent.run.started", ws, run_id, {"kind": kind})
    AGENT_ACTIVE_RUNS.labels(ws.namespace).inc()
    started = time.time()
    try:
        ws = await _wake(ws, ws.owner_id)
        if ws is None or ws.status != WorkspaceStatus.READY:
            raise HTTPException(status_code=503, detail="agent did not wake in time")
        resp = await _proxy(ws, path, body)
        if resp.status_code != 200:
            raise HTTPException(status_code=502,
                                detail=f"agent returned {resp.status_code}")
        result = resp.json()
        ti = int(result.get("tokens_in", 0) or 0)
        to = int(result.get("tokens_out", 0) or 0)
        key = _upload_transcript(str(run_id), {"request": body, "response": result})
        dur = int((time.time() - started) * 1000)
        repo.finish_agent_run(run_id, "completed", tokens_in=ti, tokens_out=to,
                              transcript_key=key, duration_ms=dur)
        AGENT_INVOCATIONS_TOTAL.labels(ws.namespace, kind, "completed").inc()
        AGENT_RUN_DURATION_SECONDS.labels(ws.namespace).observe(dur / 1000.0)
        _emit("agent.run.completed", ws, run_id, {"tokens_in": ti, "tokens_out": to, "duration_ms": dur})
        return {**result, "run_id": str(run_id)}
    except HTTPException as e:
        repo.finish_agent_run(run_id, "failed", error=str(e.detail),
                              duration_ms=int((time.time() - started) * 1000))
        AGENT_INVOCATIONS_TOTAL.labels(ws.namespace, kind, "failed").inc()
        _emit("agent.run.failed", ws, run_id, {"error": str(e.detail)})
        raise
    except Exception as e:
        repo.finish_agent_run(run_id, "failed", error=str(e)[:500],
                              duration_ms=int((time.time() - started) * 1000))
        AGENT_INVOCATIONS_TOTAL.labels(ws.namespace, kind, "failed").inc()
        _emit("agent.run.failed", ws, run_id, {"error": str(e)[:200]})
        raise HTTPException(status_code=502, detail=f"agent invocation failed: {e}")
    finally:
        AGENT_ACTIVE_RUNS.labels(ws.namespace).dec()


APPROVAL_SWEEP_INTERVAL_S = float(os.getenv("AGENTS_APPROVAL_SWEEP_SECONDS", "60"))


async def _sweep_expired_approvals() -> int:
    """One sweep: expire pending approvals past their TTL and emit agent.tool.expired for
    each (the pod's own later report finds the row settled and emits nothing, so there is
    exactly one event per expiry). Returns how many rows expired."""
    expired = await asyncio.to_thread(get_agents_repository().expire_pending_approvals)
    if not expired:
        return 0
    repo = get_repository()
    for row in expired:
        ws = repo.get_workspace(row.runtime_id) if row.runtime_id else None
        if ws is None:
            logger.warning("approval sweep: expired %s on session %s but its runtime is gone; no event", row.request_id, row.session_id)
            continue
        _emit_tool_event("expired", ws, {"session_id": str(row.session_id), "approval_id": row.request_id,
                                         "tool": row.tool, "decided_by": None})
    logger.info("approval sweep: %d pending approval(s) expired", len(expired))
    return len(expired)


async def _approval_sweep_loop() -> None:
    """Expire pending approvals past their TTL whose pod never reported (crash,
    hibernate mid-approval): the D9 default is deny."""
    while True:
        await asyncio.sleep(APPROVAL_SWEEP_INTERVAL_S)
        try:
            await _sweep_expired_approvals()
        except Exception as e:
            logger.warning("approval sweep failed: %s", e)


def start_approval_sweeper() -> "asyncio.Task | None":
    try:
        return asyncio.get_running_loop().create_task(_approval_sweep_loop(), name="approval-sweep")
    except RuntimeError:
        return None


@router.get("/lookup")
async def lookup_agent_runtime(workspace_ref: str, user: CurrentUser = Depends(get_current_user),
                               _: None = Depends(require_workspaces_enabled)):
    """Read-only twin of ``/ensure`` for browse paths (D4: browsing never provisions
    or wakes a pod): the caller's agent pod for the Workspace, or ``runtime: null``."""
    from core.compute.agent_pods import find_agent_runtime

    ref = workspace_ref.strip().lower()
    if not ref:
        raise HTTPException(status_code=400, detail="workspace_ref is required")
    principal = getattr(user, "email", None) or str(user.id)
    runtime = find_agent_runtime(get_repository(), user.id, ref, principal)
    return {"runtime": runtime}


@router.post("/ensure", status_code=200)
async def ensure_agent_runtime(body: dict = Body(default={}),
                               user: CurrentUser = Depends(get_current_user),
                               _: None = Depends(require_workspaces_enabled)):
    """Find-or-create the caller's conversational Agent pod for a Workspace
    (fc2ee8af D2: one pod per (user, workspace)). Idempotent: returns the
    existing live pod (any status — the next turn wakes it) or creates one
    from the configured agent Container (refused by create_workspace while
    agents are frozen, CAT-385). Never wakes here."""
    from api.routes.workspaces import create_workspace
    from core.compute.agent_pods import ensure_agent_runtime
    from models.compute import RuntimeType, WorkspaceCreate

    workspace_ref = str(body.get("workspace_ref") or "").strip().lower()
    if not workspace_ref:
        raise HTTPException(status_code=400, detail="workspace_ref is required")
    repo = get_repository()
    principal = getattr(user, "email", None) or str(user.id)
    slug = os.getenv("COMPUTE_AGENT_CONTAINER_SLUG", "catalyst-agent-pi")
    runtime = repo.get_runtime_by_slug(slug)
    if runtime is None:
        raise HTTPException(status_code=503, detail=f"agent Container '{slug}' is not registered")

    async def _create(name: str):
        try:
            payload = WorkspaceCreate(
                name=name, type=RuntimeType.AGENT, runtime_id=runtime.id,
                workspace_ref=workspace_ref,
                storage_gb=int(os.getenv("COMPUTE_AGENT_STORAGE_GB", "2")),
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return await create_workspace(payload, user)

    result = await ensure_agent_runtime(repo, user.id, workspace_ref, principal, _create)
    return {"runtime": result.runtime, "created": result.created}


# ── Conversational sessions (Catalyst Agents fc2ee8af, D3) ─────────────────────
# browser → BFF → here → pod. Compute mints session ids; the pod resumes them
# from its PV. Browse never wakes a pod; a turn does (runtime.waking first).

class SessionCreateIn(BaseModel):
    agent: dict = Field(default_factory=dict)


class TurnIn(BaseModel):
    message: str = Field(..., min_length=1, max_length=200_000)


SESSION_TITLE_MAX = 80


def _title_from(message: str) -> Optional[str]:
    """Rail label for an untitled session: the first message, whitespace-collapsed and capped."""
    collapsed = " ".join(message.split())
    return collapsed[:SESSION_TITLE_MAX] or None


def _guard_budget(repo, ws):
    active = repo.count_active_agent_runs(ws.id)
    if active >= MAX_CONCURRENT + QUEUE_DEPTH:
        raise HTTPException(status_code=429, detail="agent queue full — try again shortly")
    quota = getattr(ws, "token_quota_monthly", None)
    if quota:
        used = repo.agent_month_tokens(ws.id)
        if used >= quota:
            _emit("agent.budget.exceeded", ws, "-", {"used": used, "quota": quota})
            raise HTTPException(status_code=429, detail=f"monthly token quota exceeded ({used} of {quota} tokens).")


def _require_running(ws):
    if ws.status != WorkspaceStatus.READY:
        raise HTTPException(status_code=409, detail=f"agent is not running (status: {getattr(ws.status, 'value', ws.status)}); send a turn to wake it")


@router.post("/{agent_id}/sessions", status_code=201, dependencies=[Depends(refuse_new_agent_work)])
async def create_session(agent_id: UUID, body: SessionCreateIn = Body(default=SessionCreateIn()),
                         user: CurrentUser = Depends(get_current_user),
                         _: None = Depends(require_workspaces_enabled)):
    """Create the session record. The pod learns the id on the first turn (never wakes here)."""
    ws = _own_agent_or_403(agent_id, user)
    scope = _scope_for(ws, user)
    record = get_agents_repository()
    definition_id = _uuid_or_none(body.agent.get("definition_id"))
    pinned_version = None
    if definition_id is not None:
        # Pin the definition version at session start (D5); the author's later
        # edits create new versions that this session never sees.
        definition = await asyncio.to_thread(record.get_definition, scope, definition_id)
        if definition is None:
            raise HTTPException(status_code=404, detail="agent definition not found")
        raw_version = body.agent.get("version")
        if raw_version is None:
            latest = await asyncio.to_thread(record.latest_definition, definition.scope, definition.owner_ref, definition.slug)
            pinned = latest or definition
        else:
            try:
                wanted = int(raw_version)
            except (TypeError, ValueError):
                raise HTTPException(status_code=422, detail="agent.version must be an integer")
            pinned = await asyncio.to_thread(record.get_definition_version, scope, definition_id, wanted)
            if pinned is None:
                raise HTTPException(status_code=404, detail=f"agent definition version {wanted} not found")
        if pinned.deprecated_at is not None:
            raise HTTPException(status_code=409, detail=f"agent definition v{pinned.version} is deprecated")
        pinned_version = pinned.version
    row = await asyncio.to_thread(
        record.create_session,
        scope, session_id=UUID(sess.new_session_id()), runtime_id=ws.id, project_ref=getattr(ws, "project_ref", None),
        title=str(body.agent.get("title") or "") or None,
        agent_definition_id=definition_id, agent_version=pinned_version,
    )
    _emit("agent.session.created", ws, row.id, {"session_id": str(row.id)})
    return {**row.model_dump(mode="json"), "agent_id": str(ws.id), "agent_status": getattr(ws.status, "value", ws.status)}


@router.get("/{agent_id}/sessions")
async def list_sessions(agent_id: UUID, limit: int = 50, user: CurrentUser = Depends(get_current_user),
                        _: None = Depends(require_workspaces_enabled)):
    """Browse reads the record only — never wakes the pod (D4)."""
    ws = _own_agent_or_403(agent_id, user)
    scope = _scope_for(ws, user)
    rows = await asyncio.to_thread(get_agents_repository().list_sessions, scope, limit=max(1, min(limit, 200)))
    return {"sessions": [r.model_dump(mode="json") for r in rows], "agent_status": getattr(ws.status, "value", ws.status)}


@router.get("/{agent_id}/sessions/search")
async def search_sessions(agent_id: UUID, q: str, limit: int = 50, user: CurrentUser = Depends(get_current_user),
                          _: None = Depends(require_workspaces_enabled)):
    """Full-text search over the caller's messages (tsvector) — record only, never wakes."""
    ws = _own_agent_or_403(agent_id, user)
    if not q.strip():
        raise HTTPException(status_code=422, detail="q is required")
    hits = await asyncio.to_thread(get_agents_repository().search_messages, _scope_for(ws, user), q.strip(), limit=max(1, min(limit, 200)))
    return {"query": q, "hits": [h.model_dump(mode="json") for h in hits]}


MESSAGE_PAGE_MAX = 1000
MESSAGE_PAGE_DEFAULT = 500


@router.get("/{agent_id}/sessions/{session_id}")
async def get_session(agent_id: UUID, session_id: str, since_seq: int = 0, limit: int = MESSAGE_PAGE_DEFAULT,
                      user: CurrentUser = Depends(get_current_user), _: None = Depends(require_workspaces_enabled)):
    """Session + a page of messages from the record (``since_seq``/``limit``,
    ``has_more`` + ``next_seq`` for the rest). Never wakes the pod (D4)."""
    ws = _own_agent_or_403(agent_id, user)
    scope = _scope_for(ws, user)
    sid = _session_uuid(session_id)
    repo = get_agents_repository()
    row = _session_on_agent_or_404(repo, scope, ws, sid)
    page = max(1, min(limit, MESSAGE_PAGE_MAX))
    messages = await asyncio.to_thread(repo.list_messages, scope, sid, since_seq=since_seq, limit=page + 1)
    has_more = len(messages) > page
    messages = messages[:page]
    return {**row.model_dump(mode="json"), "agent_id": str(ws.id), "agent_status": getattr(ws.status, "value", ws.status),
            "process": "live" if ws.status == WorkspaceStatus.READY else "hibernated",
            "messages": [m.model_dump(mode="json") for m in messages],
            "has_more": has_more, "next_seq": messages[-1].seq if messages else since_seq}


@router.get("/{agent_id}/sessions/{session_id}/artifacts")
async def list_artifacts(agent_id: UUID, session_id: str, user: CurrentUser = Depends(get_current_user),
                         _: None = Depends(require_workspaces_enabled)):
    """The session's artifacts from the record (metadata; bodies via the message blob route)."""
    ws = _own_agent_or_403(agent_id, user)
    scope = _scope_for(ws, user)
    sid = _session_uuid(session_id)
    repo = get_agents_repository()
    _session_on_agent_or_404(repo, scope, ws, sid)
    rows = await asyncio.to_thread(repo.list_artifacts, scope, sid)
    items = [{"message_id": str(m.id), "seq": m.seq, "created_at": m.created_at, "stored": bool(m.blob_ref),
              **{k: m.content.get(k) for k in ("tool_call_id", "kind", "title", "bytes", "language")}}
             for m in rows]
    return {"session_id": str(sid), "artifacts": items}


@router.get("/{agent_id}/sessions/{session_id}/messages/{message_id}/blob")
async def get_message_blob(agent_id: UUID, session_id: str, message_id: UUID,
                           user: CurrentUser = Depends(get_current_user), _: None = Depends(require_workspaces_enabled)):
    """The full offloaded payload of a message (scope-checked), as stored."""
    from fastapi.responses import Response
    ws = _own_agent_or_403(agent_id, user)
    scope = _scope_for(ws, user)
    sid = _session_uuid(session_id)
    repo = get_agents_repository()
    _session_on_agent_or_404(repo, scope, ws, sid)
    rows = await asyncio.to_thread(repo.list_messages, scope, sid, limit=MESSAGE_PAGE_MAX * 100)
    row = next((m for m in rows if m.id == message_id), None)
    if row is None:
        raise HTTPException(status_code=404, detail="message not found")
    # Never served as html/svg from the API origin: the UI renders bodies in a sandboxed frame.
    safe = {"X-Content-Type-Options": "nosniff", "Content-Disposition": "inline"}
    is_artifact = getattr(row.kind, "value", row.kind) == "artifact"
    if not row.blob_ref:
        if is_artifact:
            return Response(content=str(row.content.get("content") or ""), media_type="text/plain; charset=utf-8", headers=safe)
        return Response(content=json.dumps(row.content, default=str), media_type="application/json", headers=safe)
    store = get_artifact_store() if is_artifact else get_blob_store()
    if store is None:
        raise HTTPException(status_code=503, detail="blob store not configured")
    from core.compute.agent_blobs import BlobStoreError
    try:
        body = await asyncio.to_thread(store.get, row.blob_ref)
    except BlobStoreError as e:
        raise HTTPException(status_code=502, detail=str(e))
    return Response(content=body, media_type="text/plain; charset=utf-8" if is_artifact else "application/json", headers=safe)


_bundle_cache: dict[str, dict[str, str]] = {}  # bundle_ref → files (bundles are immutable per version); FIFO, byte-bounded
_bundle_cache_bytes = 0
BUNDLE_CACHE_MAX_BYTES = int(os.getenv("AGENTS_SKILL_CACHE_MAX_BYTES", str(64 * 1024 * 1024)))
# pod runtime id → skill slugs last pushed to its PV (so a session needing a new skill re-materializes)
_materialized_skills: dict[UUID, frozenset[str]] = {}


def _cache_bundle(ref: str, files: dict[str, str]) -> None:
    global _bundle_cache_bytes
    size = sum(len(v.encode("utf-8")) for v in files.values())
    while _bundle_cache and _bundle_cache_bytes + size > BUNDLE_CACHE_MAX_BYTES:
        old_ref, old = next(iter(_bundle_cache.items()))
        del _bundle_cache[old_ref]
        _bundle_cache_bytes -= sum(len(v.encode("utf-8")) for v in old.values())
    _bundle_cache[ref] = files
    _bundle_cache_bytes += size


async def _owner_skill_bundles(skill_rows) -> list:
    """Every skill the owner can see (latest live version per family) as bundle files for the PV.
    The per-session `skills` spec then selects which ones Pi loads (D6)."""
    from core.compute import agent_materialize as am
    from core.compute.agent_skills import unpack_bundle
    from services.compute.agent_skills_routes import get_skill_store
    latest: dict[tuple[str, str, str], object] = {}
    for row in skill_rows:
        if row.deprecated_at is not None or not row.bundle_ref:
            continue
        key = (row.scope.value, row.owner_ref or "", row.slug)
        if key not in latest or row.version > latest[key].version:
            latest[key] = row
    store = get_skill_store()
    if store is None or not latest:
        return []
    rank = {"catalog": 0, "workspace": 1, "personal": 2}
    by_slug: dict[str, object] = {}
    for row in latest.values():  # finest scope wins a slug collision
        cur = by_slug.get(row.slug)
        if cur is None or rank.get(row.scope.value, -1) > rank.get(cur.scope.value, -1):
            by_slug[row.slug] = row
    out = []
    for row in by_slug.values():
        files = _bundle_cache.get(row.bundle_ref)
        if files is None:
            try:
                files = unpack_bundle(await asyncio.to_thread(store.get, row.bundle_ref))
            except Exception as e:
                logger.error("skill bundle %s unreadable; skipped: %s", row.bundle_ref, e)
                continue
            _cache_bundle(row.bundle_ref, files)
        out.append(am.MaterializedSkill(slug=row.slug, files=files))
    return out


async def _sync_pod_skills_safe(client, base: str, record, scope: Scope, user_id: UUID, *, reason: str):
    """Fail-soft pod → record skill sync; returns the report (None when the pod could not be asked)."""
    from services.compute.agent_skill_sync import sync_pod_skills
    from services.compute.agent_skills_routes import get_skill_store
    try:
        return await sync_pod_skills(record, get_skill_store(), scope, user_id, client, base)
    except Exception as e:
        logger.warning("pod skill sync skipped (%s): %s", reason, e)
        return None


def _skill_slugs_for_ids(skill_rows, ids) -> list[str]:
    wanted = {str(i) for i in (ids or [])}
    return [r.slug for r in skill_rows if str(r.id) in wanted]



async def _remember_from_pod(record, scope: Scope, payload: dict, client, base: str) -> str:
    """Persist one remember() note from the pod and push the memory files back; returns the notice text."""
    from core.compute import agent_memory as mem
    from core.compute.agents_repository import VersionConflict
    from services.compute.agent_memory_routes import get_memory_store, load_memory, remember_note
    store = get_memory_store()
    if store is None:
        return "memory could not be saved: no object store configured"
    try:
        index_row, topic_row = await asyncio.to_thread(remember_note, record, store, scope, str(payload.get("type") or ""),
                                                       str(payload.get("title") or ""), str(payload.get("body") or ""))
    except mem.MemoryValidationError as e:
        return f"memory not saved: {e}"
    except VersionConflict:
        return "memory not saved: the index was being edited at the same time; try again"
    except Exception as e:
        logger.error("remember failed for %s/%s: %s", scope.workspace_ref, scope.principal.id, e)
        return "memory not saved: storage error"
    try:
        files = await asyncio.to_thread(load_memory, record, store, scope)  # a partial read is never pushed
        await sess.pod_request(client, "POST", f"{base}/memory", json_body={"memory": [{"path": f.path, "content": f.content} for f in files]})
    except Exception as e:  # the record is the truth; the PV catches up at the next wake
        logger.warning("memory not pushed to the pod after remember: %s", e)
    return f"Remembered '{payload.get('title')}' in {topic_row.path} (index v{index_row.version})"


async def _materialize_pod(client, base: str, ws, record, scope: Scope, user_id: UUID, *, reason: str,
                           session_id: str, session_file: Optional[str]) -> Optional[str]:
    """45224610: push the effective agent set + settings to a pod that just woke (or
    booted fresh) and emit ONE agent.runtime.materialized event. Returns a notice
    for the client when the push failed; the turn itself still runs (the pinned
    agent spec travels inline), so a PV hiccup never blocks a conversation."""
    from core.compute import agent_materialize as am
    from services.compute.agent_settings_routes import effective_settings_for
    # skills the agent wrote on its pod reach the record (and the owner's enabled set) before we decide what to push
    await _sync_pod_skills_safe(client, base, record, scope, user_id, reason=reason)
    try:
        rows, settings, skill_rows = await asyncio.gather(
            asyncio.to_thread(record.list_definitions, scope),
            effective_settings_for(record, user_id, scope.workspace_ref),
            asyncio.to_thread(record.list_skills, scope),
        )
        # ac-2: only skills the owner enabled or a visible agent declares reach the PV
        wanted = set(enabled_skill_slugs(skill_rows, settings.enabled_skills, settings.disabled_skills))
        for d in rows:
            declared = (d.frontmatter or {}).get("skills")
            wanted.update(x for x in (declared if isinstance(declared, list) else []) if isinstance(x, str))
        bundles = await _owner_skill_bundles([r for r in skill_rows if r.slug in wanted])
        # D7: the owner's enabled MCP connections as secret-free mcp.json entries (tokens went in at spin-up)
        from services.compute.agent_mcp_wake import mcp_servers_for_pod
        mcp = await mcp_servers_for_pod(record, user_id, scope.workspace_ref)
        # D11: the owner's memory files (index + topics) ride along to /home/workspace/.pi/memory
        from services.compute.agent_memory_routes import MemoryStoreError, get_memory_store, load_memory
        try:
            memory_entries = await asyncio.to_thread(load_memory, record, get_memory_store(), scope)
            memory = [am.MaterializedMemory(e.path, e.content) for e in memory_entries]
        except MemoryStoreError as e:  # leave the PV's memory alone rather than prune it from a partial read
            logger.warning("memory not materialized for %s (%s): %s", ws.slug, reason, e)
            memory = None
        m = am.build_materialization(rows, settings, skills=bundles, mcp=mcp, memory=memory)
        report = await am.materialize_pod(client, base, m)
    except sess.PodError as e:
        logger.error("materialize on %s failed (%s): %s", ws.slug, reason, e.detail)
        return f"agent files could not be refreshed on the pod ({e.detail}); continuing with the pinned agent"
    except Exception as e:
        logger.error("materialize on %s failed (%s): %s", ws.slug, reason, e)
        return "agent files could not be refreshed on the pod; continuing with the pinned agent"
    _materialized_skills[ws.id] = frozenset(k.slug for k in m.skills)
    payload = am.event_payload(m, report, reason=reason, session_id=session_id, session_file=session_file)
    _emit_runtime_event("materialized", ws, payload)
    logger.info("materialized agent pod %s (%s): agents=%s settings=%s written=%d removed=%d", ws.slug, reason,
                payload["agents"], payload["settings_keys"], payload["written"], payload["removed"])
    return None


@router.post("/{agent_id}/skills/sync")
async def sync_skills(agent_id: UUID, user: CurrentUser = Depends(get_current_user),
                      _: None = Depends(require_workspaces_enabled)):
    """Import the skills the agent wrote on its pod into the owner's personal skills (needs an awake pod;
    a hibernated pod syncs on its next wake/turn)."""
    from services.compute.agent_skill_sync import sync_pod_skills
    from services.compute.agent_skills_routes import get_skill_store
    ws = _own_agent_or_403(agent_id, user)
    if ws.status != WorkspaceStatus.READY:
        raise HTTPException(status_code=409, detail="your agent is hibernated — its skills sync automatically on your next message")
    scope = Scope(workspace_ref=_scope_for(ws, user).workspace_ref, principal=Principal(user_id=ws.owner_id))
    base = sess.pod_base_url(ws)
    async with _http_client() as client:
        try:
            report = await sync_pod_skills(get_agents_repository(), get_skill_store(), scope, ws.owner_id, client, base)
        except sess.PodError as e:
            raise HTTPException(status_code=502, detail=f"agent pod: {e.detail}")
    return {"runtime_id": str(ws.id), **report.as_dict()}


@router.post("/{agent_id}/sessions/{session_id}/turns", dependencies=[Depends(refuse_new_agent_work)])
async def session_turn(agent_id: UUID, session_id: str, body: TurnIn, request: Request,
                       user: CurrentUser = Depends(get_current_user),
                       _: None = Depends(require_workspaces_enabled)):
    """SSE: claims the session for one turn, wakes a hibernated pod first
    (``runtime.waking``), rebuilds the pod's Pi session from the record when its
    PV has none, relays the pod's stream and records every event."""
    repo = get_repository()
    ws = _own_agent_or_403(agent_id, user)
    scope = _scope_for(ws, user)
    sid = _session_uuid(session_id)
    record = get_agents_repository()
    session_row = _session_on_agent_or_404(record, scope, ws, sid)
    _guard_budget(repo, ws)
    agent_spec = await _pinned_agent_spec(record, scope, session_row)
    # D8: settings are re-read per turn — the effective default model applies
    # to unpinned sessions and to definitions that do not set a model.
    from services.compute.agent_settings_routes import effective_settings_for
    try:
        effective = await effective_settings_for(record, user.id, scope.workspace_ref)
    except Exception as e:
        logger.error("effective settings failed for %s/%s: %s", scope.workspace_ref, user.id, e)
        raise HTTPException(status_code=503, detail="agent settings unavailable")
    # D9: the stricter of the definition's approval mode and the user's wins; never a bypass.
    # D6: which skills this session's Pi process loads = agent.skills ∪ user.enabled (or the agent's own when exclusive)
    from core.compute.agent_skills import effective_skill_slugs
    try:
        skill_rows = await asyncio.to_thread(record.list_skills, scope)
        enabled_slugs = enabled_skill_slugs(skill_rows, effective.enabled_skills, effective.disabled_skills)
    except Exception as e:
        logger.error("skills lookup failed for session %s: %s", sid, e)
        enabled_slugs = []
    session_skills = effective_skill_slugs({"skills": agent_spec.get("agent_skills"), "skills_mode": agent_spec.get("skills_mode")}, enabled_slugs)
    mode = approvals.strictest_mode(agent_spec.get("approval"), effective.approval_mode)
    approval_cfg = get_approval_config()
    rules = await asyncio.to_thread(record.list_rules, scope)
    agent_spec = {**agent_spec, "model": agent_spec.get("model") or effective.default_model, "approval": mode.value, "skills": session_skills,
                  "policy": approvals.build_policy(mode, rules, headless=False, ttl_seconds=approval_cfg.ttl_seconds)}
    # D7: a definition that names mcp_servers pins the session to that subset (the platform server is always attached)
    if agent_spec.get("mcp_servers"):
        agent_spec = {**agent_spec, "mcp": list(agent_spec["mcp_servers"])}
    turn_id = uuid4()
    if not await asyncio.to_thread(record.claim_turn, scope, sid, turn_id, stale_after_seconds=RUN_WALL_CLOCK_S):
        raise HTTPException(status_code=409, detail="a turn is already running on this session")
    run_id = repo.create_agent_run(ws.id, ws.slug, user.id, "turn")
    _emit("agent.run.started", ws, run_id, {"kind": "turn", "session_id": session_id})
    started = time.time()
    finished = {"done": False}
    recorder = SessionRecorder(record, scope, sid, turn_id=turn_id, blobs=get_blob_store())

    async def finish(status: str, usage: dict):
        if finished["done"]:
            return
        finished["done"] = True
        ti, to = int(usage.get("tokens_in", 0) or 0), int(usage.get("tokens_out", 0) or 0)
        dur = int((time.time() - started) * 1000)
        ok = status == "completed"
        repo.finish_agent_run(run_id, "completed" if ok else "failed", tokens_in=ti, tokens_out=to,
                              duration_ms=dur, error=None if ok else f"turn {status}")
        _emit("agent.run.completed" if ok else "agent.run.failed", ws, run_id,
              {"kind": "turn", "session_id": session_id, "tokens_in": ti, "tokens_out": to, "duration_ms": dur, "status": status})

    pod_ctx: dict = {}  # the live pod's client/base + the PV owner's scope, set by stream() once the pod is up

    async def record_event(raw: bytes, parser: sess.SseParser) -> list[bytes]:
        """Parse the pod's chunk, append each event to the record, and return the
        SSE bytes to send: each event re-serialized, with compute's own
        ``approval.recorded`` placed directly after an ``approval.requested``."""
        out: list[bytes] = []
        for event, data in parser.feed(raw):
            payload = data if isinstance(data, dict) else {}
            if event == "memory":
                # D11: the gated remember tool wrote a note; persist it (cap enforced), push it to the pod,
                # and tell the client as a notice — the body never rides in the record twice.
                message = await _remember_from_pod(record, pod_ctx["scope"], payload, pod_ctx["client"], pod_ctx["base"])
                await note(message)
                out.append(sess.sse_event("notice", {"session_id": str(sid), "message": message}))
                continue
            if event == "turn.end" and pod_ctx.get("client") is not None:
                # D6 follow-up: a skill the agent wrote during this turn becomes the owner's personal skill now
                report = await _sync_pod_skills_safe(pod_ctx["client"], pod_ctx["base"], record, pod_ctx["scope"],
                                                     pod_ctx["scope"].principal.id, reason="turn")
                if report is not None and report.changed:
                    await note(report.notice())
                    out.append(sess.sse_event("notice", {"session_id": str(sid), "message": report.notice()}))
            if event == "artifact":
                # D10: validated, body to MinIO, row by reference, client gets the body + ids
                art = _valid_artifact(payload)
                if art is None:
                    logger.warning("session %s: dropping an invalid artifact event from the pod", sid)
                    out.append(sess.sse_event("notice", {"session_id": str(sid), "message": "the agent produced an artifact that could not be stored (invalid or too large)"}))
                    continue
                message_id, blob_ref, stored = await _store_artifact(sid, art)
                payload = {**stored, "message_id": str(message_id), "blob_ref": blob_ref}
                data = {**art, "message_id": str(message_id), "blob_ref": blob_ref,
                        **({"truncated": True} if stored.get("truncated") else {})}
            try:
                await asyncio.to_thread(recorder.event, event, payload)
            except Exception as e:  # the record must never break the live stream
                logger.error("record append failed for session %s (%s): %s", sid, event, e)
            out.append(sess.sse_event(event, data))
            try:
                if event == "approval.requested":
                    out.append(await _record_approval_request(record, scope, ws, sid, turn_id, payload, approval_cfg))
                elif event == "approval.expired":
                    await _settle_approval(record, scope, ws, sid, str(payload.get("approval_id")), "expired", None)
                elif event == "approval.resolved" and payload.get("decision") == "deny" and "headless" in str(payload.get("reason") or ""):
                    await _settle_approval(record, scope, ws, sid, str(payload.get("approval_id")), "denied", None)
            except Exception as e:
                logger.error("approval bookkeeping failed for session %s (%s): %s", sid, event, e)
        return out

    async def note(message: str):
        try:
            await asyncio.to_thread(recorder.note_error, message)
        except Exception as e:
            logger.error("record note failed for session %s: %s", sid, e)

    async def stream():
        parser = sess.SseParser()
        current = ws
        woke = False
        try:
            if current.status != WorkspaceStatus.READY:
                yield sess.sse_event("runtime.waking", {"agent_id": str(ws.id), "session_id": session_id,
                                                        "status": getattr(current.status, "value", current.status)})
                from core.compute.agent_wake import AgentWakeError, wake_agent
                try:
                    result = await wake_agent(repo, get_provisioner(), current, ws.owner_id,
                                              timeout_s=WAKE_TIMEOUT_S, reason="turn")
                except AgentWakeError as e:
                    await finish("error", {})
                    await note(f"wake failed: {e}")
                    yield sess.sse_event("error", {"session_id": session_id, "message": str(e)})
                    return
                current = result.workspace
                woke = result.woke
            base = sess.pod_base_url(current)
            async with _http_client() as client:
                pod_ctx.update(client=client, base=base, scope=Scope(workspace_ref=scope.workspace_ref, principal=Principal(user_id=current.owner_id)))
                try:
                    view = await sess.ensure_pod_session(client, base, session_id, agent=agent_spec)
                    session_file = view.get("session_file") if isinstance(view, dict) else None
                    if session_file == "absent":
                        prior = await asyncio.to_thread(record.list_messages, scope, sid, limit=MESSAGE_PAGE_MAX * 100)
                        history = to_pi_history(prior)
                        if history:
                            rebuilt = await sess.ensure_pod_session(client, base, session_id, history=history, agent=agent_spec)
                            session_file = rebuilt.get("session_file") if isinstance(rebuilt, dict) else session_file
                            logger.info("rebuilt pod session %s from the record (%d messages)", sid, len(history))
                    # A wake, or a pod that booted since it was last materialized (flag is
                    # boot-scoped on the adapter), gets the effective agents + settings now.
                    pod_fresh = isinstance(view, dict) and view.get("materialized") is False
                    # a skill enabled/declared after the last push must reach the PV before this turn
                    skills_missing = not set(session_skills) <= _materialized_skills.get(current.id, frozenset())
                    if woke or pod_fresh or skills_missing:
                        # The PV belongs to the pod's owner: materialize THEIR agents and
                        # settings even when a super-admin is the one running the turn.
                        owner_scope = Scope(workspace_ref=scope.workspace_ref, principal=Principal(user_id=current.owner_id))
                        notice = await _materialize_pod(client, base, current, record, owner_scope, current.owner_id,
                                                        reason="wake" if woke else ("boot" if pod_fresh else "skills"), session_id=session_id,
                                                        session_file=session_file)
                        if notice:
                            yield sess.sse_event("notice", {"session_id": session_id, "message": notice})
                except sess.PodError as e:
                    await finish("error", {})
                    await note(f"agent pod rejected the session: {e.detail}")
                    yield sess.sse_event("error", {"session_id": session_id, "message": f"agent pod rejected the session: {e.detail}"})
                    return
                accepted = False
                try:
                    async for chunk in _with_keepalive(sess.relay_turn(client, base, session_id, body.message, on_turn_end=finish)):
                        if chunk is sess.KEEPALIVE:
                            yield chunk
                            continue
                        if not accepted:
                            # The pod accepted the turn: the user message enters the record
                            # first, so a pod-side rejection never leaves an orphan.
                            accepted = True
                            try:
                                await asyncio.to_thread(recorder.user_message, body.message)
                            except Exception as e:
                                logger.error("record user message failed for session %s: %s", sid, e)
                        for item in await record_event(chunk, parser):
                            yield item
                except sess.PodError as e:
                    await finish("error", {})
                    err = sess.sse_event("error", {"session_id": session_id, "message": e.detail, "status": e.status})
                    if accepted:
                        for item in await record_event(err, parser):
                            yield item
                    else:
                        yield err
        finally:
            await finish("error", {})  # no-op when turn.end already recorded
            try:
                await asyncio.to_thread(recorder.flush)
                await asyncio.to_thread(record.touch_session, scope, sid,
                                        title=None if session_row.title else _title_from(body.message))
            except Exception as e:
                logger.warning("record close-out failed for %s: %s", sid, e)
            try:
                await asyncio.to_thread(record.release_turn, scope, sid, turn_id)
            except Exception as e:
                logger.error("release_turn failed for %s (stale claim expires after %ss): %s", sid, RUN_WALL_CLOCK_S, e)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.post("/{agent_id}/sessions/{session_id}/responses")
async def session_response(agent_id: UUID, session_id: str, body: dict = Body(default={}),
                           user: CurrentUser = Depends(get_current_user),
                           _: None = Depends(require_workspaces_enabled)):
    """Approval decisions (HMAC-verified against the record, optionally remembered as a
    rule), steer, abort — forwarded to the running pod only."""
    ws = _own_agent_or_403(agent_id, user)
    _require_running(ws)
    scope = _scope_for(ws, user)
    sid = _session_uuid(session_id)
    record = get_agents_repository()
    _session_on_agent_or_404(record, scope, ws, sid)
    forward = dict(body)
    settled: "tuple[str, str] | None" = None
    if body.get("type") == "approval":
        cfg = get_approval_config()
        approval_id = str(body.get("approval_id") or "")
        row = await asyncio.to_thread(record.get_approval, scope, sid, approval_id)
        if row is None:
            raise HTTPException(status_code=404, detail="approval not found")
        if row.status.value != "pending":
            raise HTTPException(status_code=409, detail=f"approval already {row.status.value}")
        if row.expires_at <= datetime.now(timezone.utc):
            await _settle_approval(record, scope, ws, sid, approval_id, "expired", None)
            raise HTTPException(status_code=409, detail="approval expired")
        presented = str(body.get("args_hash") or "")
        if not approvals.hash_matches(cfg, row.tool, row.args, presented):
            _emit_tool_event("denied", ws, {"session_id": session_id, "approval_id": approval_id, "tool": row.tool, "reason": "args_hash mismatch"})
            raise HTTPException(status_code=409, detail="approval args_hash mismatch: the request shown does not match the record")
        decision = "allow" if body.get("decision") == "allow" else "deny"
        remember = body.get("remember")
        if decision == "allow" and remember is not None:
            try:
                rule = await asyncio.to_thread(approvals.remember_rule, record, scope, tool=row.tool, remember=remember, created_by=user.id)
            except approvals.ApprovalError as e:
                raise HTTPException(status_code=422, detail=str(e))
            forward["remember"] = {"scope": rule.scope.value, "arg_pattern": rule.arg_pattern}
            logger.info("approve-and-remember: %s rule %s for %s", rule.scope.value, rule.id, row.tool)
        settled = (approval_id, "allowed" if decision == "allow" else "denied")
    async with _http_client() as client:
        try:
            result = await sess.pod_request(client, "POST", f"{sess.pod_base_url(ws)}/sessions/{session_id}/responses", json_body=forward)
        except sess.PodError as e:
            raise HTTPException(status_code=e.status if e.status in (404, 409, 422) else 502, detail=e.detail)
    if settled is not None:
        await _settle_approval(record, scope, ws, sid, settled[0], settled[1], user.id)
    return result


class ForkIn(BaseModel):
    from_message_id: Optional[UUID] = None
    title: Optional[str] = Field(default=None, max_length=500)


@router.post("/{agent_id}/sessions/{session_id}/fork", status_code=201, dependencies=[Depends(refuse_new_agent_work)])
async def session_fork(agent_id: UUID, session_id: str, body: ForkIn = Body(default=ForkIn()),
                       user: CurrentUser = Depends(get_current_user), _: None = Depends(require_workspaces_enabled)):
    """Fork in the record: a new session sharing ancestry up to a message. The pod
    rebuilds the child's Pi session from the record on its first turn (no wake here)."""
    ws = _own_agent_or_403(agent_id, user)
    scope = _scope_for(ws, user)
    record = get_agents_repository()
    parent = _session_on_agent_or_404(record, scope, ws, _session_uuid(session_id))
    try:
        child = await asyncio.to_thread(fork_session, record, scope, parent, from_message_id=body.from_message_id, title=body.title)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    _emit("agent.session.created", ws, child.id, {"session_id": str(child.id), "forked_from": str(parent.id)})
    return {**child.model_dump(mode="json"), "agent_id": str(ws.id)}


SSE_KEEPALIVE_S = float(os.getenv("AGENTS_SSE_KEEPALIVE_SECONDS", "15"))


async def _with_keepalive(source, interval_s: float = None):
    """Yield the source's chunks, inserting an SSE comment whenever the pod is
    silent for ``interval_s`` (a parked approval can wait up to the TTL; proxies
    and browsers drop idle streams otherwise)."""
    interval = interval_s or SSE_KEEPALIVE_S
    it = source.__aiter__()
    pending = asyncio.ensure_future(it.__anext__())
    try:
        while True:
            done, _ = await asyncio.wait({pending}, timeout=interval)
            if not done:
                yield sess.KEEPALIVE
                continue
            try:
                chunk = pending.result()
            except StopAsyncIteration:
                return
            yield chunk
            pending = asyncio.ensure_future(it.__anext__())
    finally:
        if not pending.done():
            pending.cancel()
        await source.aclose()


async def _record_approval_request(record, scope: Scope, ws, sid: UUID, turn_id: UUID, data: dict, cfg) -> bytes:
    """approval.requested from the pod → approval_requests row (HMAC(args), TTL) and the
    ``approval.recorded`` event the client needs to answer (args_hash, expires_at)."""
    approval_id = str(data.get("approval_id") or "")
    tool = str(data.get("tool") or "?")
    args = data.get("args") if isinstance(data.get("args"), dict) else {"value": data.get("args")}
    digest = approvals.args_hmac(cfg, tool, args)
    expires_at = cfg.expires_at()
    try:
        await asyncio.to_thread(record.create_approval, scope, session_id=sid, request_id=approval_id, tool=tool,
                                args_hash_hmac=digest, args=args, risk=dict(data.get("risk") or {}), expires_at=expires_at,
                                turn_id=turn_id, call_id=str(data.get("tool_call_id") or "") or None)
    except Exception as e:
        logger.error("approval row for %s/%s failed: %s", sid, approval_id, e)
    return sess.sse_event("approval.recorded", {"session_id": str(sid), "turn_id": str(turn_id), "approval_id": approval_id,
                                                "tool": tool, "args_hash": digest, "expires_at": expires_at.isoformat(),
                                                "ttl_seconds": cfg.ttl_seconds})


async def _settle_approval(record, scope: Scope, ws, sid: UUID, approval_id: str, status: str, decided_by) -> None:
    """Record the outcome and emit agent.tool.approved|denied|expired (metadata only)."""
    from models.agents import ApprovalStatus
    row = await asyncio.to_thread(record.decide_approval, scope, sid, approval_id, status=ApprovalStatus(status), decided_by=decided_by)
    if row is None:
        return
    verb = {"allowed": "approved", "denied": "denied", "expired": "expired"}[status]
    _emit_tool_event(verb, ws, {"session_id": str(sid), "approval_id": approval_id, "tool": row.tool,
                                "decided_by": str(decided_by) if decided_by else None})


async def _pinned_agent_spec(record, scope: Scope, session_row) -> dict:
    """What the pod realizes for this session: the pinned definition's system
    prompt + model (D5). An unpinned session runs the plain Pi defaults."""
    if session_row.agent_definition_id is None:
        return {}
    version = session_row.agent_version
    definition = await asyncio.to_thread(record.get_definition_version, scope, session_row.agent_definition_id, version) if version else None
    if definition is None:
        # Fail closed (D9): a session must never silently drop its agent's prompt,
        # tool policy and approval mode because the pin can no longer be resolved.
        raise HTTPException(status_code=409, detail=f"the session's pinned agent definition (v{version}) is no longer available")
    fm = definition.frontmatter
    declared = fm.get("skills") if isinstance(fm.get("skills"), list) else []
    return {"definition_id": str(definition.id), "version": definition.version, "name": fm.get("name") or definition.slug,
            "agent_skills": [s for s in declared if isinstance(s, str)], "skills_mode": fm.get("skills_mode"),
            "mcp_servers": [m for m in (fm.get("mcp_servers") if isinstance(fm.get("mcp_servers"), list) else []) if isinstance(m, str)],
            "model": fm.get("model"), "system_prompt": definition.system_prompt,
            "tools": fm.get("tools") or {}, "approval": fm.get("approval")}


def _session_uuid(session_id: str) -> UUID:
    try:
        return UUID(session_id)
    except ValueError:
        raise HTTPException(status_code=422, detail="invalid session id")


def _uuid_or_none(value) -> "UUID | None":
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


@router.post("/{agent_id}/invoke", dependencies=[Depends(refuse_new_agent_work)])
async def invoke(agent_id: UUID, body: dict = Body(default={}),
                 user: CurrentUser = Depends(get_current_user),
                 _: None = Depends(require_workspaces_enabled)):
    return await _run(agent_id, "invoke", "/invoke", body, user)


@router.post("/{agent_id}/chat", dependencies=[Depends(refuse_new_agent_work)])
async def chat(agent_id: UUID, body: dict = Body(default={}),
               user: CurrentUser = Depends(get_current_user),
               _: None = Depends(require_workspaces_enabled)):
    return await _run(agent_id, "chat", "/chat", body, user)


@router.get("/{agent_id}/runs")
async def runs(agent_id: UUID, limit: int = 50,
               user: CurrentUser = Depends(get_current_user),
               _: None = Depends(require_workspaces_enabled)):
    ws = _agent_or_403(agent_id, user)
    quota = getattr(ws, "token_quota_monthly", None)
    return {
        "runs": get_repository().list_agent_runs(ws.id, limit),
        "month_tokens": get_repository().agent_month_tokens(ws.id),
        "token_quota_monthly": quota,
        "always_on": bool(getattr(ws, "always_on", False)),
    }
