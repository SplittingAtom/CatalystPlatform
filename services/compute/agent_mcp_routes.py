"""MCP connections (spec fc2ee8af D7, ticket 570fa7aa) — ``/agents/mcp/*``.

Register once (workspace admin or personal), connect per user: an API key, or
the control-plane OAuth flow (``…/oauth/start`` → browser → ``…/oauth/callback``).
Every credential is sealed with the env-var wrapping key before it touches
Postgres and is only ever opened inside one request (a probe) or one wake (the
provisioner's token Secret). Responses carry presence flags, never values.
Consent: a connection exposes nothing until the user consents to a pinned
``tools/list``; the default selection is the readOnlyHint tools; a later change
upstream flips the connection to ``needs_reconsent`` and hides what changed.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional
from uuid import UUID

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field

from api.middleware.auth import get_current_user
from api.routes.workspaces import require_workspaces_enabled
from core.compute import env_crypto
from core.compute import mcp_client as mc
from core.compute import mcp_connections as cx
from core.compute import mcp_oauth as oa
from core.compute.mcp_ssrf import SsrfError, validate_mcp_url
from models.agents import McpConnection, McpRegistration, Principal, Scope
from models.auth import CurrentUser
from services.compute.agent_definitions_routes import _require_member, _scope
from services.compute.agent_settings_routes import _is_workspace_admin

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/agents/mcp", tags=["agents-mcp"])

PUBLIC_URL_ENV = "AGENTS_PUBLIC_FOUNDRY_URL"
CALLBACK_PATH = "/agents/connections/callback"
CLIENT_METADATA_PATH = "/bff/agents/mcp/client-metadata.json"
OAUTH_STATE_TTL = timedelta(minutes=10)
CLIENT_NAME = "Catalyst Foundry"
AuthKind = Literal["oauth", "api_key", "none"]


# ── wiring (patched in tests) ──────────────────────────────────────────────────
def _record():
    from services.compute.agents import get_agents_repository
    return get_agents_repository()


def get_mcp_key() -> bytes:
    """The envelope wrapping key (shared with env-var secrets); missing = secret storage disabled."""
    from core.compute.config import get_compute_settings
    raw = get_compute_settings().env_wrapping_key
    if not raw:
        raise HTTPException(status_code=503, detail="secret storage is disabled: no COMPUTE_ENV_WRAPPING_KEY configured")
    try:
        return env_crypto.normalize_key(raw)
    except env_crypto.EnvCryptoError as e:
        raise HTTPException(status_code=503, detail=f"wrapping key invalid: {e}")


def state_key() -> bytes:
    from services.compute.agents import get_approval_config
    return get_approval_config().hmac_key


def state_digest(state: str) -> str:
    """Only a hash of the state is stored (a DB read must not be enough to complete a flow)."""
    import hashlib
    return hashlib.sha256(state.encode("utf-8")).hexdigest()


def public_base_url() -> str:
    base = (os.environ.get(PUBLIC_URL_ENV) or "").strip().rstrip("/")
    if not base:
        raise HTTPException(status_code=503, detail=f"OAuth connections need {PUBLIC_URL_ENV} (the Foundry public URL) configured")
    return base


def http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=mc.DEFAULT_TIMEOUT_S, follow_redirects=False)


def _emit(verb: str, workspace_ref: str, user: CurrentUser, data: dict[str, Any]) -> None:
    try:
        from core.event_publishers import publish_agent_mcp_event
        publish_agent_mcp_event(verb, workspace_ref, user_id=str(user.id), user_email=getattr(user, "email", "") or "", data=data)
    except Exception as e:  # events are best-effort
        logger.warning("agent.mcp.%s event not published: %s", verb, e)


# ── bodies ─────────────────────────────────────────────────────────────────────
class RegistrationIn(BaseModel):
    model_config = {"extra": "forbid"}
    workspace_ref: str
    scope: Literal["workspace", "personal"] = "personal"
    name: str = Field(..., pattern=r"^[A-Za-z0-9_-]{1,64}$")
    url: str = Field(..., max_length=2048)
    auth_kind: AuthKind = "oauth"


class WorkspaceIn(BaseModel):
    model_config = {"extra": "forbid"}
    workspace_ref: str


class ApiKeyConnectIn(WorkspaceIn):
    api_key: str = Field(..., min_length=1, max_length=4096)
    header: Literal["Authorization", "X-API-Key"] = "Authorization"


class OAuthStartIn(WorkspaceIn):
    scope: Optional[str] = Field(default=None, max_length=512)


class OAuthCallbackIn(WorkspaceIn):
    state: str = Field(..., max_length=128)
    code: str = Field(..., max_length=4096)
    iss: Optional[str] = Field(default=None, max_length=2048)


class ConsentIn(WorkspaceIn):
    tools_hash: str = Field(..., max_length=64)
    exposed_tools: Optional[list[str]] = Field(default=None, max_length=500)


# ── helpers ────────────────────────────────────────────────────────────────────
def _user_scope(workspace_ref: str, user: CurrentUser) -> Scope:
    return _scope(workspace_ref, user)


async def _registration_or_404(repo, scope: Scope, registration_id: UUID) -> McpRegistration:
    row = await asyncio.to_thread(repo.get_registration, scope, registration_id)
    if row is None:
        raise HTTPException(status_code=404, detail="registration not found")
    return row


async def _connection_or_404(repo, scope: Scope, connection_id: UUID) -> McpConnection:
    row = await asyncio.to_thread(repo.get_connection, scope, connection_id)
    if row is None:
        raise HTTPException(status_code=404, detail="connection not found")
    return row


async def _may_manage(reg: McpRegistration, scope: Scope, user: CurrentUser) -> bool:
    if reg.scope == "personal":
        return reg.owner_ref == str(scope.principal.id)
    return await _is_workspace_admin(scope.workspace_ref, user)


async def _probe(url: str, headers: dict[str, str]) -> mc.ProbeResult:
    async with http_client() as client:
        return await mc.probe(url, headers=headers, http_client=client)


def _probe_failure(e: mc.McpProbeError) -> HTTPException:
    if isinstance(e, mc.McpAuthRequired):
        return HTTPException(status_code=422, detail="the server rejected the credential (401)")
    if isinstance(e, mc.McpInsufficientScope):
        return HTTPException(status_code=422, detail=f"the credential lacks scope {e.scope or '?'} (403)")
    return HTTPException(status_code=502, detail=f"could not reach the MCP server ({e.__class__.__name__})")


async def _pin_and_connect(repo, scope: Scope, reg: McpRegistration, result: mc.ProbeResult, **cred: Any) -> dict[str, Any]:
    """Pin tools/list on the registration, upsert the caller's connection (nothing exposed yet), reply with consent."""
    await asyncio.to_thread(repo.set_registration_tools, scope, reg.id, tools_hash=result.tools_hash, snapshot=result.snapshot)
    existing = await asyncio.to_thread(repo.connection_for_registration, scope, reg.id)
    keep = {"exposed_tools": existing.exposed_tools, "consented_tools_hash": existing.consented_tools_hash,
            "consented_snapshot": existing.consented_snapshot} if existing else {}
    status = "connected" if not existing or existing.consented_tools_hash in (None, result.tools_hash) else "needs_reconsent"
    conn = await asyncio.to_thread(repo.upsert_connection, scope, registration_id=reg.id, status=status, **cred,
                                   consented_tools_hash=keep.get("consented_tools_hash"))
    if keep:
        conn = await asyncio.to_thread(repo.update_connection, scope, conn.id, exposed_tools=keep["exposed_tools"],
                                       consented_snapshot=keep["consented_snapshot"]) or conn
    view = cx.consent_view(result.snapshot, consented_snapshot=conn.consented_snapshot, exposed=conn.exposed_tools)
    return {"connection": conn.model_dump(mode="json", exclude={"consented_snapshot"}), "consent": view.as_dict()}


# ── registrations ──────────────────────────────────────────────────────────────
@router.get("/registrations")
async def list_registrations(workspace_ref: str, user: CurrentUser = Depends(get_current_user),
                             _: None = Depends(require_workspaces_enabled)):
    scope = _user_scope(workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    repo = _record()
    regs, conns = await asyncio.gather(asyncio.to_thread(repo.list_registrations, scope), asyncio.to_thread(repo.list_connections, scope))
    by_reg = {c.registration_id: c for c in conns}
    return {"registrations": [cx.summarize(r, by_reg.get(r.id)) for r in regs], "workspace_ref": scope.workspace_ref}


@router.post("/registrations", status_code=201)
async def create_registration(body: RegistrationIn, user: CurrentUser = Depends(get_current_user),
                              _: None = Depends(require_workspaces_enabled)):
    scope = _user_scope(body.workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    if body.scope == "workspace" and not await _is_workspace_admin(scope.workspace_ref, user):
        raise HTTPException(status_code=403, detail="only a workspace admin can register a server for the workspace")
    try:
        url = await asyncio.to_thread(validate_mcp_url, body.url)
    except SsrfError as e:
        raise HTTPException(status_code=422, detail=str(e))
    repo = _record()
    try:
        row = await asyncio.to_thread(repo.create_registration, scope, registration_scope=body.scope, name=body.name, url=url,
                                      auth_kind=body.auth_kind)
    except Exception as e:  # unique (scope, owner, name)
        if "uq_mcp_registrations" in str(e) or "duplicate" in str(e).lower():
            raise HTTPException(status_code=409, detail=f"a {body.scope} registration named {body.name!r} already exists")
        raise
    return cx.summarize(row, None)


@router.delete("/registrations/{registration_id}", status_code=204)
async def delete_registration(registration_id: UUID, body: WorkspaceIn = Body(...), user: CurrentUser = Depends(get_current_user),
                              _: None = Depends(require_workspaces_enabled)):
    scope = _user_scope(body.workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    repo = _record()
    reg = await _registration_or_404(repo, scope, registration_id)
    if not await _may_manage(reg, scope, user):
        raise HTTPException(status_code=403, detail="only the author or a workspace admin can remove this registration")
    mine = await asyncio.to_thread(repo.connection_for_registration, scope, registration_id)
    await asyncio.to_thread(repo.delete_registration, scope, registration_id)
    if mine is not None:
        await _prune_enabled(repo, user.id, scope.workspace_ref, {mine.id})
    _emit("revoked", scope.workspace_ref, user, {"registration_id": str(registration_id), "name": reg.name, "reason": "registration deleted"})
    return None


# ── connect: API key ───────────────────────────────────────────────────────────
@router.post("/registrations/{registration_id}/connect/api-key")
async def connect_api_key(registration_id: UUID, body: ApiKeyConnectIn, user: CurrentUser = Depends(get_current_user),
                          _: None = Depends(require_workspaces_enabled)):
    scope = _user_scope(body.workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    repo = _record()
    reg = await _registration_or_404(repo, scope, registration_id)
    if reg.auth_kind == "oauth":
        raise HTTPException(status_code=422, detail="this server is registered for OAuth; use the OAuth connect flow")
    key = get_mcp_key()
    try:
        result = await _probe(reg.url, cx.credential_headers("api_key", body.api_key, header=body.header))
    except mc.McpProbeError as e:
        raise _probe_failure(e)
    reply = await _pin_and_connect(repo, scope, reg, result, api_key_enc=cx.seal(body.api_key, key), issuer=body.header,
                                   access_token_enc=None, refresh_token_enc=None, scopes=[], expires_at=None)
    _emit("connected", scope.workspace_ref, user, {"registration_id": str(reg.id), "name": reg.name, "auth_kind": "api_key",
                                                   "connection_id": reply["connection"]["id"], "tools": len(result.snapshot)})
    return reply


# ── connect: OAuth (control-plane client) ──────────────────────────────────────
@router.get("/client-metadata.json")
async def client_metadata():
    """Our CIMD document (public): client_id = this URL, PKCE public client."""
    base = public_base_url()
    return oa.client_metadata_document(client_id=f"{base}{CLIENT_METADATA_PATH}", redirect_uris=[f"{base}{CALLBACK_PATH}"],
                                       client_name=CLIENT_NAME)


@router.post("/registrations/{registration_id}/connect/oauth/start")
async def oauth_start(registration_id: UUID, body: OAuthStartIn, user: CurrentUser = Depends(get_current_user),
                      _: None = Depends(require_workspaces_enabled)):
    scope = _user_scope(body.workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    repo = _record()
    reg = await _registration_or_404(repo, scope, registration_id)
    if reg.auth_kind != "oauth":
        raise HTTPException(status_code=422, detail="this server is not registered for OAuth")
    base = public_base_url()
    key = get_mcp_key()
    redirect_uri, cimd_url = f"{base}{CALLBACK_PATH}", f"{base}{CLIENT_METADATA_PATH}"
    async with http_client() as client:
        hint = None
        try:
            await mc.probe(reg.url, headers={}, http_client=client)
        except mc.McpAuthRequired as e:
            hint = e
        except mc.McpProbeError as e:
            raise _probe_failure(e)
        try:
            d = await oa.discover(reg.url, http=client, resource_metadata_url=hint.resource_metadata_url if hint else None)
            existing = await asyncio.to_thread(repo.get_oauth_client, reg.id, d.issuer)
            if existing is None:
                r = await oa.register_client(d, http=client, redirect_uri=redirect_uri, client_metadata_url=cimd_url, client_name=CLIENT_NAME)
                existing = await asyncio.to_thread(repo.upsert_oauth_client, reg.id, issuer=d.issuer, client_id=r.client_id,
                                                   client_secret_enc=cx.seal(r.client_secret, key) if r.client_secret else None,
                                                   auth_method=r.auth_method,
                                                   metadata={**r.metadata, "token_endpoint": d.token_endpoint, "resource": d.resource,
                                                             "iss_required": bool(d.metadata.get("iss_required"))})
        except (oa.OAuthError, SsrfError) as e:
            raise HTTPException(status_code=422, detail=str(e))
    pkce, state = oa.new_pkce(), oa.new_state(str(user.id), key=state_key())
    # least privilege: only what the server asked for in its 401 (or what the user chose); the server applies its default otherwise
    scope_req = body.scope or (hint.scope if hint else None)
    await asyncio.to_thread(repo.create_oauth_state, scope, state=state_digest(state), registration_id=reg.id,
                            code_verifier_enc=cx.seal(pkce.code_verifier, key), resource=d.resource, scope_requested=scope_req,
                            issuer=d.issuer, token_endpoint=d.token_endpoint, redirect_uri=redirect_uri,
                            expires_at=datetime.now(timezone.utc) + OAUTH_STATE_TTL)
    url = oa.authorize_url(d, client_id=existing.client_id, redirect_uri=redirect_uri, state=state, pkce=pkce, scope=scope_req)
    return {"authorize_url": url, "state": state, "issuer": d.issuer, "scope": scope_req}


@router.post("/registrations/{registration_id}/connect/oauth/callback")
async def oauth_callback(registration_id: UUID, body: OAuthCallbackIn, user: CurrentUser = Depends(get_current_user),
                         _: None = Depends(require_workspaces_enabled)):
    scope = _user_scope(body.workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    repo = _record()
    reg = await _registration_or_404(repo, scope, registration_id)
    if not oa.state_belongs_to(str(user.id), body.state, key=state_key()):
        raise HTTPException(status_code=403, detail="this authorization was not started by you")
    pending = await asyncio.to_thread(repo.pop_oauth_state, state_digest(body.state), user.id)
    if pending is None or pending.registration_id != reg.id or pending.workspace_ref != scope.workspace_ref:
        raise HTTPException(status_code=409, detail="authorization request expired or already used; start again")
    key = get_mcp_key()
    client_row = await asyncio.to_thread(repo.get_oauth_client, reg.id, pending.issuer or "")
    if client_row is None:
        raise HTTPException(status_code=409, detail="OAuth client registration missing; start again")
    async with http_client() as client:
        try:
            tok = await oa.exchange_code(token_endpoint=pending.token_endpoint or "", issuer=pending.issuer or "", http=client,
                                         code=body.code, code_verifier=cx.open_sealed(pending.code_verifier_enc, key) or "",
                                         redirect_uri=pending.redirect_uri, resource=pending.resource, client_id=client_row.client_id,
                                         client_secret=cx.open_sealed(client_row.client_secret_enc, key), auth_method=client_row.auth_method,
                                         returned_iss=body.iss, iss_required=bool((client_row.metadata or {}).get("iss_required")))
        except oa.OAuthError as e:
            raise HTTPException(status_code=422, detail=str(e))
        try:
            result = await mc.probe(reg.url, headers=cx.credential_headers("oauth", tok.access_token), http_client=client)
        except mc.McpInsufficientScope as e:
            # scope union on 403: tell the client to start again with the wider scope
            raise HTTPException(status_code=409, detail=f"insufficient scope; retry with scope '{oa.scope_union(tok.scope, e.scope)}'")
        except mc.McpProbeError as e:
            raise _probe_failure(e)
    reply = await _pin_and_connect(repo, scope, reg, result, issuer=pending.issuer, access_token_enc=cx.seal(tok.access_token, key),
                                   refresh_token_enc=cx.seal(tok.refresh_token, key) if tok.refresh_token else None, api_key_enc=None,
                                   scopes=(tok.scope or "").split(), expires_at=cx.expires_at_from(tok.expires_in))
    _emit("connected", scope.workspace_ref, user, {"registration_id": str(reg.id), "name": reg.name, "auth_kind": "oauth",
                                                   "connection_id": reply["connection"]["id"], "tools": len(result.snapshot)})
    return reply


# ── connections ────────────────────────────────────────────────────────────────
@router.get("/connections")
async def list_connections(workspace_ref: str, user: CurrentUser = Depends(get_current_user),
                           _: None = Depends(require_workspaces_enabled)):
    scope = _user_scope(workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    repo = _record()
    conns, regs = await asyncio.gather(asyncio.to_thread(repo.list_connections, scope), asyncio.to_thread(repo.list_registrations, scope))
    by_id = {r.id: r for r in regs}
    out = []
    for c in conns:
        reg = by_id.get(c.registration_id)
        view = cx.consent_view(reg.tools_snapshot if reg else [], consented_snapshot=c.consented_snapshot, exposed=c.exposed_tools)
        out.append({**c.model_dump(mode="json", exclude={"consented_snapshot"}), "registration": None if reg is None else
                    {"id": str(reg.id), "name": reg.name, "url": reg.url, "auth_kind": reg.auth_kind, "scope": reg.scope,
                     "tools_hash": reg.tools_hash}, "consent": view.as_dict()})
    return {"connections": out, "workspace_ref": scope.workspace_ref}


@router.post("/connections/{connection_id}/consent")
async def consent(connection_id: UUID, body: ConsentIn, user: CurrentUser = Depends(get_current_user),
                  _: None = Depends(require_workspaces_enabled)):
    scope = _user_scope(body.workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    repo = _record()
    conn = await _connection_or_404(repo, scope, connection_id)
    reg = await _registration_or_404(repo, scope, conn.registration_id)
    if not reg.tools_hash or reg.tools_hash != body.tools_hash:
        raise HTTPException(status_code=409, detail="the server's tool list changed since you looked; reload and consent again")
    exposed = cx.exposed_subset(body.exposed_tools, reg.tools_snapshot)
    updated = await asyncio.to_thread(repo.update_connection, scope, conn.id, exposed_tools=exposed, consented_tools_hash=reg.tools_hash,
                                      consented_snapshot=reg.tools_snapshot, status="connected")
    view = cx.consent_view(reg.tools_snapshot, consented_snapshot=reg.tools_snapshot, exposed=exposed)
    return {"connection": (updated or conn).model_dump(mode="json", exclude={"consented_snapshot"}), "consent": view.as_dict()}


@router.post("/connections/{connection_id}/recheck")
async def recheck(connection_id: UUID, body: WorkspaceIn, user: CurrentUser = Depends(get_current_user),
                  _: None = Depends(require_workspaces_enabled)):
    """Re-read tools/list with the stored credential; a changed pin flips the connection to needs_reconsent."""
    scope = _user_scope(body.workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    repo = _record()
    conn = await _connection_or_404(repo, scope, connection_id)
    reg = await _registration_or_404(repo, scope, conn.registration_id)
    key = get_mcp_key()
    secrets = await asyncio.to_thread(repo.list_connection_secrets, scope, [conn.id])
    if not secrets:
        raise HTTPException(status_code=404, detail="connection not found")
    headers = await _headers_for(repo, scope, reg, secrets[0], key)
    try:
        result = await _probe(reg.url, headers)
    except mc.McpProbeError as e:
        if isinstance(e, (mc.McpAuthRequired, mc.McpInsufficientScope)):  # the credential is the problem, not the network
            await asyncio.to_thread(repo.update_connection, scope, conn.id, status="error")
        raise _probe_failure(e)
    await asyncio.to_thread(repo.set_registration_tools, scope, reg.id, tools_hash=result.tools_hash, snapshot=result.snapshot)
    d = mc.diff(conn.consented_snapshot, result.snapshot) if conn.consented_snapshot else None
    changed = bool(conn.consented_tools_hash) and conn.consented_tools_hash != result.tools_hash
    status = "needs_reconsent" if changed else ("connected" if conn.consented_tools_hash else conn.status)
    updated = await asyncio.to_thread(repo.update_connection, scope, conn.id, status=status)
    if changed:
        _emit("tools_changed", scope.workspace_ref, user, {"registration_id": str(reg.id), "name": reg.name, "connection_id": str(conn.id),
                                                           "changed": d.changed if d else [], "added": d.added if d else [], "removed": d.removed if d else []})
    view = cx.consent_view(result.snapshot, consented_snapshot=conn.consented_snapshot, exposed=conn.exposed_tools)
    return {"connection": (updated or conn).model_dump(mode="json", exclude={"consented_snapshot"}), "consent": view.as_dict(), "changed": changed}


@router.delete("/connections/{connection_id}", status_code=204)
async def revoke(connection_id: UUID, body: WorkspaceIn = Body(...), user: CurrentUser = Depends(get_current_user),
                 _: None = Depends(require_workspaces_enabled)):
    scope = _user_scope(body.workspace_ref, user)
    await _require_member(scope.workspace_ref, user)
    repo = _record()
    conn = await _connection_or_404(repo, scope, connection_id)
    await asyncio.to_thread(repo.delete_connection, scope, conn.id)
    await _prune_enabled(repo, user.id, scope.workspace_ref, {conn.id})
    from services.compute.agent_mcp_wake import drop_pod_tokens
    await drop_pod_tokens(user.id, scope.workspace_ref, getattr(user, "email", None) or str(user.id))
    _emit("revoked", scope.workspace_ref, user, {"connection_id": str(conn.id), "registration_id": str(conn.registration_id)})
    return None


async def _prune_enabled(repo, user_id: UUID, workspace_ref: str, gone: set[UUID]) -> None:
    """A deleted connection must not linger in the user's enabled_connections (the next settings write
    would be rejected as stale); prune both user levels, best-effort."""
    for level_ws in (workspace_ref, None):
        try:
            current = await asyncio.to_thread(repo.get_user_settings, user_id, level_ws)
            if current is None or not current.enabled_connections or not (set(current.enabled_connections) & gone):
                continue
            kept = [i for i in current.enabled_connections if i not in gone]
            await asyncio.to_thread(repo.upsert_user_settings, user_id, level_ws, current.model_copy(update={"enabled_connections": kept}))
        except Exception as e:  # never fail the revoke over bookkeeping
            logger.warning("enabled_connections not pruned for %s (%s): %s", user_id, level_ws, e)


async def _headers_for(repo, scope: Scope, reg: McpRegistration, row, key: bytes) -> dict[str, str]:
    """Credential headers for a control-plane probe, refreshing an expiring OAuth token first."""
    from core.compute.mcp_wake import resolve_token
    try:
        token, header = await resolve_token(repo, scope, reg, row, key, http_factory=http_client)
    except cx.CredentialError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return cx.credential_headers(reg.auth_kind, token, header=header)
