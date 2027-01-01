"""Identity routes: Traefik forward-auth + credential provisioning + sync.

/auth/forward is the trust boundary for the operator UI hostname: Traefik
strips inbound X-WEBAUTH-* headers, calls this endpoint, and copies the
response headers onto the upstream request. Forgejo (reverse-proxy auth
mode, auto-registration on) creates/logs in the shadow user.
"""

import hashlib
import logging
import os
import re
import time

import httpx
import jwt as pyjwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from ..auth import (
    RESERVED_FORGE_NAMES, CatalystUser, decode_token, forgejo_username_for, require_git_user,
    require_user)
from ..catalyst_identity import bearer_token, catalyst_user_id
from ..http_client import get_client
from .settings import require_may_see

logger = logging.getLogger(__name__)
router = APIRouter()

COMPUTE_URL = os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000").rstrip("/")


@router.get("/auth/forward")
async def forward_auth(request: Request):
    """Validate the Catalyst session for Traefik forwardAuth.

    Accepts the GoTrue JWT from the shared-domain cookie (browser SSO) or
    an Authorization bearer (curl / automation). 401 keeps Forgejo
    anonymous — never authenticates on inbound X-WEBAUTH-* headers, which
    Traefik strips before this point anyway.
    """
    settings = request.app.state.settings
    token = ""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header.removeprefix("Bearer ")
    if not token:
        token = request.cookies.get(settings.auth_cookie_name, "")
    if not token:
        raise HTTPException(status_code=401, detail="no catalyst session")
    try:
        payload = decode_token(token, settings.supabase_jwt_secret)
    except pyjwt.PyJWTError:
        raise HTTPException(status_code=401, detail="invalid or expired session")
    email = payload.get("email", "")
    if not payload.get("sub") or not email:
        raise HTTPException(status_code=401, detail="token missing claims")

    # Forgejo signs in whoever has this username, without comparing the email.
    await request.app.state.sync.own_account(email)
    name = (payload.get("user_metadata") or {}).get("display_name") or email.split("@")[0]
    return Response(status_code=200, headers={
        "X-WEBAUTH-USER": forgejo_username_for(email),
        "X-WEBAUTH-EMAIL": email,
        "X-WEBAUTH-FULLNAME": name,
    })


@router.get("/auth/forward-admin")
async def forward_auth_admin(request: Request):
    """Forward-auth for OPERATOR-ONLY surfaces (Grafana). 200 only for platform
    super-admins; 401 without a session, 403 for non-admins. Validates the
    Catalyst session then confirms super-admin via the api /auth/me (GBAC).
    """
    import os

    import httpx

    settings = request.app.state.settings
    token = ""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header.removeprefix("Bearer ")
    if not token:
        token = request.cookies.get(settings.auth_cookie_name, "")
    if not token:
        raise HTTPException(status_code=401, detail="no catalyst session")
    try:
        payload = decode_token(token, settings.supabase_jwt_secret)
    except pyjwt.PyJWTError:
        raise HTTPException(status_code=401, detail="invalid or expired session")
    email = payload.get("email", "")
    if not email:
        raise HTTPException(status_code=401, detail="token missing claims")

    api_base = os.getenv("CATALYST_API_URL", "http://api:8000").rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(f"{api_base}/auth/me",
                                    headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError:
        raise HTTPException(status_code=503, detail="admin check unavailable")
    is_admin = False
    if resp.status_code == 200:
        data = resp.json()
        role_raw = data.get("role")
        role = str((role_raw.get("name") if isinstance(role_raw, dict) else role_raw) or "user")
        is_admin = bool(data.get("is_super_admin")) or role in ("admin", "super_admin")
    if not is_admin:
        raise HTTPException(status_code=403, detail="platform admin required")
    return Response(status_code=200, headers={
        "X-WEBAUTH-USER": email, "X-WEBAUTH-EMAIL": email,
    })


@router.get("/auth/forward-app")
async def forward_auth_app(request: Request):
    """Forward-auth for Application Runtimes (v1.3 D9). Enforces the app's access
    tier by the requested subdomain (X-Forwarded-Host):
      * authenticated — any valid Catalyst session
      * workspace     — a member of the app's Workspace (Forgejo org)
      * private       — the app owner only
    (public apps don't route through this middleware.) On success injects
    X-Catalyst-User / X-Catalyst-Email onto the upstream app request.
    """
    import os

    import httpx

    settings = request.app.state.settings
    # 1) Validate the Catalyst session.
    token = ""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header.removeprefix("Bearer ")
    if not token:
        token = request.cookies.get(settings.auth_cookie_name, "")
    if not token:
        raise HTTPException(status_code=401, detail="no catalyst session")
    try:
        payload = decode_token(token, settings.supabase_jwt_secret)
    except pyjwt.PyJWTError:
        raise HTTPException(status_code=401, detail="invalid or expired session")
    email = payload.get("email", "")
    uid = payload.get("sub", "")
    if not email or not uid:
        raise HTTPException(status_code=401, detail="token missing claims")

    # 2) Which app? Derive the subdomain from the forwarded host.
    host = (request.headers.get("X-Forwarded-Host")
            or request.headers.get("Host") or "")
    subdomain = host.split(".", 1)[0] if host else ""
    if not subdomain:
        raise HTTPException(status_code=400, detail="no app host")

    # 3) Look up the app's access metadata (tier / owner / workspace).
    compute_url = os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000").rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(f"{compute_url}/apps/access",
                                 params={"subdomain": subdomain},
                                 headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="app lookup failed")
    if r.status_code == 404:
        raise HTTPException(status_code=404, detail="app not found")
    if r.status_code != 200:
        raise HTTPException(status_code=403, detail="not authorized")
    app = r.json()
    tier = app.get("access_tier", "workspace")

    # 4) Enforce the tier.
    allowed = False
    if tier in ("public", "authenticated"):
        allowed = True
    elif tier == "private":
        # The owner is recorded by Catalyst user id, which is not the token's
        # subject (``uid``): comparing the two refused every owner (CAT-391).
        # No id, or no recorded owner, is nobody.
        owner_id = str(app.get("owner_id") or "")
        caller_id = await catalyst_user_id(token, uid)
        allowed = bool(owner_id) and bool(caller_id) and caller_id == owner_id
    elif tier == "workspace":
        org = app.get("workspace")
        if org:
            try:
                username = forgejo_username_for(email)
                forgejo = request.app.state.forgejo
                resp = await forgejo.sudo("GET", f"/orgs/{org}/members/{username}", username)
                allowed = (resp.status_code in (200, 204)
                           and await forgejo.is_account_of(username, email))
            except Exception:
                allowed = False
    if not allowed:
        raise HTTPException(status_code=403, detail="not authorized for this app")

    return Response(status_code=200, headers={
        "X-Catalyst-User": forgejo_username_for(email),
        "X-Catalyst-Email": email,
    })


# A notebook or editor page makes hundreds of requests; a yes is kept this long.
_RUNTIME_OK_SECONDS = 15.0
_RUNTIME_OK_MAX = 2048
_runtime_ok: dict[tuple[str, str], float] = {}
_RUNTIME_HOST = re.compile(r"ws-([a-z0-9]+)\.")


def _without_cookie(header: str, name: str) -> str:
    return "; ".join(part.strip() for part in header.split(";")
                     if part.strip() and part.split("=", 1)[0].strip() != name)


@router.get("/auth/forward-runtime")
async def forward_auth_runtime(request: Request):
    """Forward-auth for development Runtimes at ``ws-<slug>.<domain>`` (CAT-426).

    Their images run without a login, so this is the only thing between the
    address and a shell. Compute decides, by the rule that also guards the Open
    button: the owner, a super-admin, or a group the Runtime is shared with.

    A request another origin's page makes is refused: the session cookie is sent
    from every sibling host, published applications included. The session does
    not reach the Runtime either, whose owner could read it: Traefik replaces
    Cookie and Authorization with what is answered here.
    """
    settings = request.app.state.settings
    authorization = request.headers.get("Authorization", "")
    cookie = request.headers.get("Cookie", "")
    bearer = bearer_token(authorization)
    token = bearer or request.cookies.get(settings.auth_cookie_name, "")
    if not token:
        raise HTTPException(status_code=401, detail="Sign in to Catalyst to open this Runtime")
    try:
        payload = decode_token(token, settings.supabase_jwt_secret)
    except pyjwt.PyJWTError:
        raise HTTPException(status_code=401, detail="invalid or expired session")
    if not payload.get("sub") or not payload.get("email"):
        raise HTTPException(status_code=401, detail="token missing claims")

    host = (request.headers.get("X-Forwarded-Host")
            or request.headers.get("Host") or "").split(":", 1)[0].lower()
    match = _RUNTIME_HOST.match(host)
    if match is None:
        raise HTTPException(status_code=400, detail="no runtime host")
    origin = request.headers.get("Origin")
    if origin is not None and origin.split("://", 1)[-1].split(":", 1)[0].lower() != host:
        raise HTTPException(status_code=403, detail="request from another site")

    key = (hashlib.sha256(token.encode()).hexdigest(), match.group(1))
    now = time.monotonic()
    if _runtime_ok.get(key, 0.0) <= now:
        try:
            r = await get_client().get(
                f"{COMPUTE_URL}/dev-runtimes/access", params={"slug": match.group(1)},
                headers={"Authorization": f"Bearer {token}"},
                timeout=httpx.Timeout(10.0, connect=5.0))
        except httpx.HTTPError:
            raise HTTPException(status_code=502, detail="runtime lookup failed")
        if r.status_code != 200:
            # 403 for an unknown Runtime too: who may not open it learns nothing.
            raise HTTPException(status_code=403, detail="not authorized for this runtime")
        if len(_runtime_ok) >= _RUNTIME_OK_MAX:
            _runtime_ok.clear()
        _runtime_ok[key] = now + _RUNTIME_OK_SECONDS

    passed = {"Cookie": _without_cookie(cookie, settings.auth_cookie_name),
              "Authorization": "" if bearer else authorization}
    return Response(status_code=200, headers={k: v for k, v in passed.items() if v})


class WorkspaceCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=40, pattern=r"^[a-z][a-z0-9-]*$")


@router.post("/workspaces", status_code=201)
async def create_workspace(payload: WorkspaceCreate, request: Request,
                           user: CatalystUser = Depends(require_user)):
    """Create a Workspace = Forgejo org (creator becomes Owner; base teams
    provisioned per the v1 GBAC mapping). PAIRED with compute's
    services/compute/foundry_write.py ``POST /foundry/workspaces``."""
    sync = request.app.state.sync
    # Asked first, so that a refused request creates no git account.
    if (payload.name in RESERVED_FORGE_NAMES
            or await request.app.state.forgejo.account(payload.name) is not None):
        raise HTTPException(status_code=409, detail="workspace name already taken")
    await sync.ensure_user(user.email, user.email.split("@")[0], True)
    return await sync.ensure_workspace_org(payload.name, user.forgejo_username)


class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=60, pattern=r"^[a-zA-Z0-9._-]+$")
    private: bool = True
    description: str = ""


@router.post("/workspaces/{org}/projects", status_code=201)
async def create_project(org: str, payload: ProjectCreate, request: Request,
                         user: CatalystUser = Depends(require_git_user)):
    """Create a Project = repo in the Workspace org (impersonated). PAIRED with
    compute's services/compute/foundry_write.py (same repo-create body)."""
    await require_may_see(request, org, user)
    resp = await request.app.state.forgejo.sudo(
        "POST", f"/orgs/{org}/repos", user.forgejo_username,
        json={"name": payload.name, "private": payload.private,
              "description": payload.description, "auto_init": True,
              "default_branch": "main"},
    )
    if resp.status_code == 409 or resp.status_code == 422:
        raise HTTPException(status_code=409, detail="project name already taken")
    if resp.status_code == 403:
        raise HTTPException(status_code=403, detail="you cannot create projects in this workspace")
    if resp.status_code != 201:
        raise HTTPException(status_code=502, detail=f"project create failed ({resp.status_code})")
    body = resp.body
    return {"name": body.get("name"), "full_name": body.get("full_name"),
            "private": body.get("private"), "clone_url": body.get("clone_url")}


class SshKeyCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=100)
    key: str = Field(..., min_length=32)


@router.get("/me")
async def me(request: Request, user: CatalystUser = Depends(require_user)):
    """Identity + role for the nav user menu. Proxies the Catalyst API's
    /auth/me for role/admin resolution (GBAC lives there)."""
    import os

    import httpx

    api_base = os.getenv("CATALYST_API_URL", "http://api:8000").rstrip("/")
    display_name, role, is_admin = "", "user", False
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(f"{api_base}/auth/me", headers={
                "Authorization": request.headers.get("Authorization", "")})
        if resp.status_code == 200:
            data = resp.json()
            display_name = data.get("display_name") or data.get("full_name") or ""
            # /auth/me returns role as an OBJECT ({name, ...}) or null —
            # normalize to a plain string so clients can render it directly.
            role_raw = data.get("role")
            if isinstance(role_raw, dict):
                role = str(role_raw.get("name") or "user")
            else:
                role = str(role_raw or "user")
            is_admin = bool(data.get("is_super_admin")) or role in ("admin", "super_admin")
    except httpx.HTTPError:
        pass
    return {
        "email": user.email,
        "forgejo_username": user.forgejo_username,
        "display_name": display_name or user.email.split("@")[0],
        "role": role,
        "is_admin": is_admin,
    }


@router.post("/me/ssh-keys", status_code=201)
async def add_my_ssh_key(payload: SshKeyCreate, request: Request,
                         user: CatalystUser = Depends(require_user)):
    sync = request.app.state.sync
    await sync.ensure_user(user.email, user.email.split("@")[0], True)
    return await sync.add_ssh_key(user.forgejo_username, payload.title, payload.key)


# ── Workspace SSH keys (compute-injected; NOT Forgejo git keys) ──────────────
# Proxied to the compute service, which owns storage, validation, and the
# authorized_keys resync into running development Runtimes.

async def _compute_ssh_keys(request: Request, method: str, path: str = ""):
    from .instances_global import COMPUTE_SERVICE_URL
    from ..http_client import get_client

    token = request.headers.get("Authorization", "")
    body = await request.body() if method == "POST" else None
    try:
        return await get_client().request(
            method, f"{COMPUTE_SERVICE_URL}/me/ssh-keys{path}",
            headers={"Authorization": token,
                     **({"Content-Type": "application/json"} if body else {})},
            content=body, timeout=30)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="compute service unavailable")


def _passthrough_error(resp) -> None:
    detail = "ssh key operation failed"
    try:
        detail = resp.json().get("detail", detail)
    except Exception:
        pass
    raise HTTPException(status_code=resp.status_code, detail=detail)


@router.get("/me/workspace-ssh-keys")
async def list_workspace_ssh_keys(request: Request,
                                  user: CatalystUser = Depends(require_user)):
    resp = await _compute_ssh_keys(request, "GET")
    if resp.status_code != 200:
        _passthrough_error(resp)
    return resp.json()


@router.post("/me/workspace-ssh-keys", status_code=201)
async def add_workspace_ssh_key(request: Request,
                                user: CatalystUser = Depends(require_user)):
    resp = await _compute_ssh_keys(request, "POST")
    if resp.status_code != 201:
        _passthrough_error(resp)
    return resp.json()


@router.delete("/me/workspace-ssh-keys/{key_id}", status_code=204)
async def delete_workspace_ssh_key(key_id: str, request: Request,
                                   user: CatalystUser = Depends(require_user)):
    resp = await _compute_ssh_keys(request, "DELETE", f"/{key_id}")
    if resp.status_code != 204:
        _passthrough_error(resp)


@router.post("/me/tokens", status_code=201)
async def mint_my_token(request: Request, user: CatalystUser = Depends(require_user)):
    """Mint a managed Forgejo PAT (shown once; rotated after 30 days)."""
    sync = request.app.state.sync
    await sync.ensure_user(user.email, user.email.split("@")[0], True)
    return await sync.mint_managed_pat(user.forgejo_username)


@router.get("/me/tokens")
async def list_my_tokens(request: Request, user: CatalystUser = Depends(require_git_user)):
    return await request.app.state.sync.list_managed_pats(user.forgejo_username)


@router.post("/sync/reconcile")
async def reconcile(request: Request, user: CatalystUser = Depends(require_user)):
    """Drift repair (nightly job runs this too). Super-admin only."""
    identity = request.app.state.identity
    record = await identity.get_user_by_email(user.email)
    if record is None or not record.is_super_admin:
        raise HTTPException(status_code=403, detail="super admin required")
    return await request.app.state.sync.reconcile()
