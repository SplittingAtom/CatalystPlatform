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
from uuid import UUID

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from core.compute import agent_sessions as sess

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


def _emit(event: str, ws, run_id, data: dict):
    try:
        from core.event_publishers import publish_runtime_event
        publish_runtime_event(
            event.replace("agent.run.", "run_"), ws.slug, ws.id,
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


@router.post("/ensure", status_code=200)
async def ensure_agent_runtime(body: dict = Body(default={}),
                               user: CurrentUser = Depends(get_current_user),
                               _: None = Depends(require_workspaces_enabled)):
    """Find-or-create the caller's conversational Agent pod for a Workspace
    (fc2ee8af D2: one pod per (user, workspace)). Idempotent: returns the
    existing live pod (any status — the next turn wakes it) or creates one
    from the configured agent Container. Never wakes here."""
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


@router.post("/{agent_id}/sessions", status_code=201)
async def create_session(agent_id: UUID, body: SessionCreateIn = Body(default=SessionCreateIn()),
                         user: CurrentUser = Depends(get_current_user),
                         _: None = Depends(require_workspaces_enabled)):
    """Mint a session id. The pod learns it on the first turn (never wakes here)."""
    ws = _agent_or_403(agent_id, user)
    return {"id": sess.new_session_id(), "agent_id": str(ws.id), "agent_status": getattr(ws.status, "value", ws.status),
            "agent": body.agent, "created_by": str(user.id)}


@router.get("/{agent_id}/sessions/{session_id}")
async def get_session(agent_id: UUID, session_id: str, user: CurrentUser = Depends(get_current_user),
                      _: None = Depends(require_workspaces_enabled)):
    ws = _agent_or_403(agent_id, user)
    cold = {"id": session_id, "agent_id": str(ws.id), "agent_status": getattr(ws.status, "value", ws.status),
            "process": "hibernated", "messages": [], "pending_approvals": []}
    if ws.status != WorkspaceStatus.READY:
        return cold
    async with _http_client() as client:
        try:
            view = await sess.pod_request(client, "GET", f"{sess.pod_base_url(ws)}/sessions/{session_id}")
        except sess.PodError as e:
            if e.status == 404:
                return {**cold, "process": "cold"}
            raise HTTPException(status_code=502, detail=e.detail)
    return {**view, "agent_id": str(ws.id), "agent_status": "ready"}


@router.post("/{agent_id}/sessions/{session_id}/turns")
async def session_turn(agent_id: UUID, session_id: str, body: TurnIn, request: Request,
                       user: CurrentUser = Depends(get_current_user),
                       _: None = Depends(require_workspaces_enabled)):
    """SSE: wakes a hibernated pod first (client sees ``runtime.waking``), then relays the pod's turn."""
    import re as _re
    if not _re.match(sess.SESSION_ID_RE, session_id):
        raise HTTPException(status_code=422, detail="invalid session id")
    repo = get_repository()
    ws = _agent_or_403(agent_id, user)
    _guard_budget(repo, ws)
    run_id = repo.create_agent_run(ws.id, ws.slug, user.id, "turn")
    _emit("agent.run.started", ws, run_id, {"kind": "turn", "session_id": session_id})
    started = time.time()
    finished = {"done": False}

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

    async def stream():
        current = ws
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
                    yield sess.sse_event("error", {"session_id": session_id, "message": str(e)})
                    return
                current = result.workspace
            base = sess.pod_base_url(current)
            async with _http_client() as client:
                try:
                    await sess.ensure_pod_session(client, base, session_id)
                except sess.PodError as e:
                    await finish("error", {})
                    yield sess.sse_event("error", {"session_id": session_id, "message": f"agent pod rejected the session: {e.detail}"})
                    return
                try:
                    async for chunk in sess.relay_turn(client, base, session_id, body.message, on_turn_end=finish):
                        yield chunk
                except sess.PodError as e:
                    await finish("error", {})
                    yield sess.sse_event("error", {"session_id": session_id, "message": e.detail, "status": e.status})
        finally:
            await finish("error", {})  # no-op when turn.end already recorded

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.post("/{agent_id}/sessions/{session_id}/responses")
async def session_response(agent_id: UUID, session_id: str, body: dict = Body(default={}),
                           user: CurrentUser = Depends(get_current_user),
                           _: None = Depends(require_workspaces_enabled)):
    """Approval decisions, steer, abort — forwarded to the running pod only."""
    ws = _agent_or_403(agent_id, user)
    _require_running(ws)
    async with _http_client() as client:
        try:
            return await sess.pod_request(client, "POST", f"{sess.pod_base_url(ws)}/sessions/{session_id}/responses", json_body=body)
        except sess.PodError as e:
            raise HTTPException(status_code=e.status if e.status in (404, 409, 422) else 502, detail=e.detail)


@router.post("/{agent_id}/sessions/{session_id}/fork", status_code=201)
async def session_fork(agent_id: UUID, session_id: str, user: CurrentUser = Depends(get_current_user),
                       _: None = Depends(require_workspaces_enabled)):
    """Fork a session (wakes the pod: the fork needs the parent's PV file)."""
    repo = get_repository()
    ws = _agent_or_403(agent_id, user)
    ws = await _wake(ws, ws.owner_id, reason="fork")
    base = sess.pod_base_url(ws)
    async with _http_client() as client:
        try:
            await sess.ensure_pod_session(client, base, session_id)
            child = await sess.pod_request(client, "POST", f"{base}/sessions/{session_id}/fork", json_body={})
        except sess.PodError as e:
            raise HTTPException(status_code=e.status if e.status == 404 else 502, detail=e.detail)
    return {**child, "agent_id": str(ws.id)}


@router.post("/{agent_id}/invoke")
async def invoke(agent_id: UUID, body: dict = Body(default={}),
                 user: CurrentUser = Depends(get_current_user),
                 _: None = Depends(require_workspaces_enabled)):
    return await _run(agent_id, "invoke", "/invoke", body, user)


@router.post("/{agent_id}/chat")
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
