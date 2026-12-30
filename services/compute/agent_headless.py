"""Headless parity (spec fc2ee8af D12, ticket 8ab9f985) — ``POST /agents/definitions/{id}/invoke``.

A published agent definition (gallery or workspace) runs headlessly under the
Workspace's service account: compute get-or-creates the account (its API key
sealed with the env-var wrapping key), ensures one shared headless Pi pod per
Workspace that boots with that key as its lake/MCP credential, wakes it, and
calls the adapter's one-shot ``/invoke`` with the definition realized as the
session spec and a ``headless + auto`` approval policy — un-allow-listed tools
are denied by the pod, never approved. The run row (D16: ``agent_runs`` + a
30-day MinIO transcript) carries the service account as caller and a status
that reflects denials; every denial is also an ``agent.tool.denied`` event.
The same helper serves a Reaction whose dispatch names a definition.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any, Optional
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.middleware.auth import get_current_user
from api.routes.workspaces import get_provisioner, get_repository, require_workspaces_enabled
from core.compute.agent_freeze import refuse_if_frozen
from core.compute import agent_headless as hl
from core.compute import env_crypto
from core.compute.agent_wake import AgentWakeError, wake_agent
from core.compute.agents_repository import AgentsRepository
from models.agents import AgentDefinition, Principal, Scope
from models.auth import CurrentUser
from services.compute.workspace_membership import is_workspace_member

DEFAULT_SERVICE_ACCOUNT_ROLE = "Viewer"

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/agents/definitions", tags=["agents-headless"])
RUN_WALL_CLOCK_S = 1800          # 30-min per-run guard (D15)
WAKE_TIMEOUT_S = 90


# ── wiring (patched in tests) ──────────────────────────────────────────────────
_agents_repo: Optional[AgentsRepository] = None


def get_agents_repository() -> AgentsRepository:
    """Process-wide repository (compute schema; pool search_path = compute,public)."""
    global _agents_repo
    if _agents_repo is None:
        from config.settings import get_app_db_uri
        uri = get_app_db_uri()
        if not uri:
            raise HTTPException(status_code=500, detail="Application database not configured")
        _agents_repo = AgentsRepository(uri)
    return _agents_repo


def _record():
    return get_agents_repository()


def _compute_repo():
    return get_repository()


def _auth_repo():
    from config.settings import get_app_db_uri
    from core.auth_repository import AuthRepository
    return AuthRepository(get_app_db_uri())


def _wrapping_key() -> bytes:
    """The envelope wrapping key (shared with env-var secrets); missing = secret storage disabled."""
    from core.compute.config import get_compute_settings
    raw = get_compute_settings().env_wrapping_key
    if not raw:
        raise HTTPException(status_code=503, detail="secret storage is disabled: no COMPUTE_ENV_WRAPPING_KEY configured")
    try:
        return env_crypto.normalize_key(raw)
    except env_crypto.EnvCryptoError as e:
        raise HTTPException(status_code=503, detail=f"wrapping key invalid: {e}")


def _scope(workspace_ref: Optional[str], user: CurrentUser) -> Scope:
    if not workspace_ref:
        raise HTTPException(status_code=422, detail="workspace_ref is required")
    try:
        return Scope(workspace_ref=workspace_ref.strip().lower(), principal=Principal(user_id=user.id))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


async def _require_member(workspace_ref: str, user: CurrentUser) -> None:
    """Running a Workspace's agents needs membership (D2 tenancy)."""
    if not await is_workspace_member(workspace_ref, user):
        raise HTTPException(status_code=403, detail="not a member of this Workspace")


def _approval_ttl_seconds() -> int:
    """Sent to the pod with the policy. Nobody can answer an unattended run, so it never waits this long."""
    return max(30, int(os.getenv("AGENTS_APPROVAL_TTL_SECONDS") or 3600))


def _default_model(record, user_id: UUID, workspace_ref: str) -> str:
    return (record.stored_default_model(user_id, workspace_ref)
            or (os.getenv("AGENTS_DEFAULT_MODEL") or "catalyst/code").strip())


async def _create_pod(payload, user: CurrentUser, service_account_id: UUID):
    """In-process create: the only path that may bind a pod to a service account."""
    from api.routes.workspaces import _create_workspace
    return await _create_workspace(payload, user, headless_service_account_id=service_account_id)


async def _ensure_pod(workspace_ref: str, user: CurrentUser, service_account_id: UUID):
    """The Workspace's shared headless pod (bound to this Workspace + its SA, whoever owns the row;
    created by this caller when missing)."""
    from models.compute import RuntimeType, WorkspaceCreate
    repo = _compute_repo()
    existing = hl.find_shared_agent_runtime(repo, workspace_ref, service_account_id)
    if existing is not None:
        return existing
    slug = os.getenv("COMPUTE_AGENT_CONTAINER_SLUG", "catalyst-agent-pi")
    runtime = repo.get_runtime_by_slug(slug)
    if runtime is None:
        raise HTTPException(status_code=503, detail=f"agent Container '{slug}' is not registered")
    payload = WorkspaceCreate(name=hl.headless_pod_name(workspace_ref), type=RuntimeType.AGENT, runtime_id=runtime.id,
                              workspace_ref=workspace_ref, storage_gb=int(os.getenv("COMPUTE_AGENT_STORAGE_GB", "2")))
    try:
        return await _create_pod(payload, user, service_account_id)
    except Exception:
        raced = hl.find_shared_agent_runtime(repo, workspace_ref, service_account_id)
        if raced is not None:
            return raced
        raise


async def _wake(ws, owner_id):
    """Wake-on-invoke (D14): start a hibernated agent, poll until
    ready, emit ``agent.runtime.woke``. Raises 503 when it cannot."""
    try:
        result = await wake_agent(get_repository(), get_provisioner(), ws, owner_id,
                                  timeout_s=WAKE_TIMEOUT_S, reason="headless")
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


async def _pod_invoke(ws, body: dict) -> dict:
    resp = await _proxy(ws, "/invoke", body)
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"agent returned {resp.status_code}")
    return resp.json()


def _emit_tool_denied(ws, data: dict) -> None:
    try:
        from core.event_publishers import publish_agent_tool_event
        publish_agent_tool_event("denied", ws.slug, ws.id, data=data)
    except Exception as e:  # events are best-effort
        logger.warning("agent.tool.denied event not published: %s", e)


def _emit_run(event: str, ws, run_id, data: dict) -> None:
    try:
        from core.event_publishers import publish_runtime_event
        publish_runtime_event(
            event.replace("agent.run.", "run_"), ws.slug, ws.id, runtime=ws,
            runtime_type="agent",
            data={"run_id": str(run_id), "event": event, **data})
    except Exception:
        pass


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


# ── service account ────────────────────────────────────────────────────────────
def _default_role_id(auth_repo) -> Optional[UUID]:
    """The least-privileged lake role a Workspace service account gets (AGENTS_SERVICE_ACCOUNT_ROLE,
    default Viewer); None when the role does not exist (the SA then has no lake permissions)."""
    wanted = (os.getenv("AGENTS_SERVICE_ACCOUNT_ROLE", DEFAULT_SERVICE_ACCOUNT_ROLE) or "").strip().lower()
    if not wanted:
        return None
    try:
        for role in auth_repo.get_all_roles():
            if (getattr(role, "name", "") or "").strip().lower() == wanted:
                return role.id
    except Exception as e:
        logger.warning("service account role lookup failed: %s", e)
    logger.warning("service account role %r not found; the Workspace service account gets no role", wanted)
    return None


def ensure_workspace_service_account(record, auth_repo, workspace_ref: str, actor_id: Optional[UUID], key: bytes) -> tuple[UUID, str]:
    """Get-or-create the Workspace's service account; its key is sealed at creation (shown to nobody).
    Race-safe: when two first invocations collide, the sealed row is inserted once (DO NOTHING) and the
    loser revokes the service account it created; a failed seal also revokes it, so no SA is ever left
    with a live key nobody holds."""
    name = hl.service_account_name(workspace_ref)
    row = record.get_agent_service_account(workspace_ref)
    if row is not None:
        return row.service_account_id, name
    from models.auth import ServiceAccountCreate
    created = auth_repo.create_service_account(
        ServiceAccountCreate(name=name, description=f"Catalyst Foundry headless agents for workspace {workspace_ref}",
                             role_id=_default_role_id(auth_repo)), created_by=actor_id)
    try:
        api_key = getattr(created, "api_key", None) or getattr(created, "key", None)
        if not api_key:
            raise RuntimeError("service account created without a key")
        sealed = record.create_agent_service_account(workspace_ref=workspace_ref, service_account_id=created.id,
                                                     api_key_enc=env_crypto.encrypt(str(api_key), key), created_by=actor_id)
    except Exception:
        _revoke_service_account(auth_repo, created.id, actor_id)
        raise
    if sealed is None or sealed.service_account_id != created.id:  # lost the race: another seal landed first
        _revoke_service_account(auth_repo, created.id, actor_id)
        winner = record.get_agent_service_account(workspace_ref)
        if winner is None:
            raise RuntimeError("workspace service account vanished during creation")
        return winner.service_account_id, name
    logger.info("workspace service account %s created for %s", name, workspace_ref)
    return created.id, name


def _revoke_service_account(auth_repo, account_id: UUID, actor_id: Optional[UUID]) -> None:
    try:
        auth_repo.delete_service_account(account_id, actor_id)
    except Exception as e:  # never mask the original failure
        logger.warning("could not revoke orphaned workspace service account %s: %s", account_id, e)


# ── the headless spec ──────────────────────────────────────────────────────────
def headless_agent_spec(definition: AgentDefinition, rules, *, ttl_seconds: int, default_model: Optional[str]) -> dict[str, Any]:
    fm = definition.frontmatter or {}
    declared = fm.get("skills") if isinstance(fm.get("skills"), list) else []
    mcp = fm.get("mcp_servers") if isinstance(fm.get("mcp_servers"), list) else []
    spec: dict[str, Any] = {
        "definition_id": str(definition.id), "version": definition.version, "name": fm.get("name") or definition.slug,
        "system_prompt": definition.system_prompt, "model": fm.get("model") or default_model, "tools": fm.get("tools") or {},
        "approval": hl.APPROVAL_MODE, "skills": [s for s in declared if isinstance(s, str)],
        "policy": hl.build_policy(rules, ttl_seconds=ttl_seconds),
    }
    if mcp:
        spec["mcp"] = [m for m in mcp if isinstance(m, str)]
    return spec


class InvokeIn(BaseModel):
    model_config = {"extra": "forbid"}
    workspace_ref: str
    input: str = Field(..., min_length=1, max_length=200_000)
    correlation_id: Optional[str] = Field(default=None, max_length=128)


async def invoke_definition_headless(*, definition_id: UUID, workspace_ref: str, input_text: str, user: CurrentUser,
                                     correlation_id: Optional[str] = None, source: str = "manual") -> dict[str, Any]:
    """The whole headless run; shared by the route and the Reactions dispatcher."""
    refuse_if_frozen()
    record, repo = _record(), _compute_repo()
    scope_ws = _scope(workspace_ref, user).workspace_ref
    # tenancy: every caller (the route AND the Reactions dispatcher acting for a Reaction's owner)
    # must be a member of the Workspace whose service account and pod will run the definition
    await _require_member(scope_ws, user)
    definition = await asyncio.to_thread(record.get_published_definition, definition_id)
    if definition is None:
        raise HTTPException(status_code=404, detail="published agent definition not found (personal agents cannot run headlessly)")
    if definition.scope.value == "workspace" and definition.workspace_ref != scope_ws:
        raise HTTPException(status_code=404, detail="published agent definition not found in this workspace")
    key = _wrapping_key()
    sa_id, sa_name = await asyncio.to_thread(ensure_workspace_service_account, record, _auth_repo(), scope_ws, user.id, key)
    sa_scope = Scope(workspace_ref=scope_ws, principal=Principal(service_account_id=sa_id))
    rules = await asyncio.to_thread(record.list_rules, sa_scope)
    try:
        default_model = await asyncio.to_thread(_default_model, record, user.id, scope_ws)
    except Exception:
        default_model = None
    spec = headless_agent_spec(definition, rules, ttl_seconds=_approval_ttl_seconds(), default_model=default_model)
    ws = await _ensure_pod(scope_ws, user, sa_id)
    run_id = repo.create_agent_run(ws.id, ws.slug, sa_id, "invoke")
    _emit_run("agent.run.started", ws, run_id, {"kind": "invoke", "source": source, "principal": "service_account",
                                                 "service_account_id": str(sa_id), "definition_id": str(definition.id),
                                                 **({"correlation_id": correlation_id} if correlation_id else {})})
    started = time.time()
    try:
        ws = await _wake(ws, ws.owner_id)
        result = await _pod_invoke(ws, {"input": input_text, "agent": spec})
    except HTTPException as e:
        repo.finish_agent_run(run_id, "failed", error=str(e.detail), duration_ms=int((time.time() - started) * 1000))
        _emit_run("agent.run.failed", ws, run_id, {"error": str(e.detail)})
        raise
    except Exception as e:
        repo.finish_agent_run(run_id, "failed", error=str(e)[:500], duration_ms=int((time.time() - started) * 1000))
        _emit_run("agent.run.failed", ws, run_id, {"error": str(e)[:200]})
        raise HTTPException(status_code=502, detail=f"headless invocation failed: {e.__class__.__name__}")
    denials = [str(d) for d in (result.get("denials") or []) if d]
    for tool in denials:
        _emit_tool_denied(ws, {"run_id": str(run_id), "tool": tool, "principal": "service_account", "service_account_id": str(sa_id),
                               "definition_id": str(definition.id), "reason": "headless auto mode: not allow-listed"})
    ti, to = int(result.get("tokens_in", 0) or 0), int(result.get("tokens_out", 0) or 0)
    status = hl.run_status(denials)
    key_ = _upload_transcript(str(run_id), {"request": {"input": input_text, "definition_id": str(definition.id), "principal": sa_name},
                                            "response": {**result, "denials": denials}})
    dur = int((time.time() - started) * 1000)
    repo.finish_agent_run(run_id, status, tokens_in=ti, tokens_out=to, transcript_key=key_, duration_ms=dur, error=hl.denial_summary(denials))
    _emit_run("agent.run.completed", ws, run_id, {"kind": "invoke", "status": status, "denials": len(denials), "tokens_in": ti,
                                                   "tokens_out": to, "duration_ms": dur, "principal": "service_account"})
    return {"run_id": str(run_id), "status": status, "output": result.get("output", ""), "denials": denials,
            "principal": {"kind": "service_account", "service_account_id": str(sa_id), "name": sa_name},
            "runtime_id": str(ws.id), "definition": {"id": str(definition.id), "slug": definition.slug, "version": definition.version},
            "tokens_in": ti, "tokens_out": to}


@router.post("/{definition_id}/invoke")
async def invoke_definition(definition_id: UUID, body: InvokeIn, user: CurrentUser = Depends(get_current_user),
                            _: None = Depends(require_workspaces_enabled)):
    scope = _scope(body.workspace_ref, user)
    return await invoke_definition_headless(definition_id=definition_id, workspace_ref=scope.workspace_ref, input_text=body.input,
                                            user=user, correlation_id=body.correlation_id)
