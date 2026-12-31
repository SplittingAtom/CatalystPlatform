"""Compute-owned authorization for the env-var subsystem.

Per WS spec 2e20b90c the compute service owns ALL authz decisions, so it
must be able to determine workspace-admin and project-admin itself. Those
authorities live in Forgejo:

  * workspace admin  = member of the workspace org's built-in ``Owners`` team
  * project admin    = repo ``.permissions.admin`` on ``{owner}/{repo}``

This is a minimal admin-token Forgejo client (mirrors the BFF's
``services/workspaces/app/forgejo.py``, kept separate so the compute service
stays a self-contained deployable). The admin token lives only here.

Downward hierarchical reach WITHIN scope (never upward):
  * platform admin  -> everything
  * workspace admin -> their workspace AND all its projects
  * project admin   -> their project only

Fail-closed: any Forgejo error denies (returns False). A platform
super-admin is checked first and never touches Forgejo, so admin access
survives a Forgejo outage.
"""

from __future__ import annotations

import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import quote

import httpx

from models.auth import CurrentUser
from models.env_vars import EnvScopeLevel

logger = logging.getLogger(__name__)

# Org listing pagination: Forgejo caps ``limit`` at MAX_RESPONSE_ITEMS (50 by
# default) and may silently clamp it lower, so a short page is NOT treated as
# the last one — only an empty page (or a page adding nothing new) stops.
_ORG_PAGE_LIMIT = 50
_ORG_MAX_PAGES = 200


class ForgejoUnavailable(Exception):
    """Forgejo could not answer a directory query. Never carries the body."""


# Short-lived read-only tokens minted so a Runtime can clone a private Project
# (WS b4378503). The name carries the UTC issue stamp so stale ones can be pruned.
CLONE_TOKEN_PREFIX = "catalyst-clone-"
CLONE_TOKEN_SCOPES = ["read:repository"]
# Per-commit push tokens (WS c234101b): minted right before the portal's
# Commit pushes, revoked right after; the same stamp lets leftovers be pruned.
PUSH_TOKEN_PREFIX = "catalyst-push-"
PUSH_TOKEN_SCOPES = ["write:repository"]
# Per-deploy fetch tokens (CAT-417): minted right before a deploy's git fetch,
# revoked right after.
DEPLOY_TOKEN_PREFIX = "catalyst-deploy-"
_MANAGED_TOKEN_PREFIXES = (CLONE_TOKEN_PREFIX, PUSH_TOKEN_PREFIX, DEPLOY_TOKEN_PREFIX)
_STAMP_FMT = "%Y%m%d%H%M%S"
_STAMP_LEN = 14
# PAIRED with services/workspaces/app/routes/identity.py create_workspace /
# sync.ensure_workspace_org: the base team every Workspace org gets.
MEMBERS_TEAM = {
    "name": "members",
    "permission": "write",
    "units": ["repo.code", "repo.releases", "repo.pulls", "repo.actions"],
}

# Mirrors services/workspaces/app/auth.py — Forgejo rejects these as usernames.
_RESERVED_FORGE_NAMES = {
    "admin", "api", "assets", "attachments", "avatar", "avatars", "captcha",
    "devtest", "explore", "ghost", "issues", "login", "manifest.json",
    "metrics", "milestones", "new", "notifications", "org", "pulls", "repo",
    "repo-avatars", "robots.txt", "search", "ssh_info", "swagger.v1.json",
    "user", "v2",
}


def forgejo_username_for(email: str) -> str:
    """Derive the shadow Forgejo username for a Catalyst user (email
    localpart, normalized, reserved names suffixed). Mirrors the BFF."""
    localpart = email.split("@", 1)[0].lower()
    normalized = re.sub(r"[^a-z0-9-]", "-", localpart).strip("-")
    if not normalized:
        return ""
    if normalized in _RESERVED_FORGE_NAMES:
        normalized = f"{normalized}-cat"
    return normalized


class ForgejoAuthz:
    """Async Forgejo lookups for env-var authorization.

    Construct with ``base_url`` + ``admin_token``. Every lookup fails closed.
    ``admin_user``/``admin_password`` enable the basic-auth calls (token
    management, which Forgejo refuses over token auth).
    """

    def __init__(self, base_url: str, admin_token: str, *, admin_user: str = "",
                 admin_password: str = "", timeout: float = 10.0):
        self._base_url = base_url.rstrip("/")
        self._admin_token = admin_token
        self._admin_user = admin_user
        self._admin_password = admin_password
        self._timeout = timeout

    @property
    def enabled(self) -> bool:
        """Whether Forgejo-backed tiers can be evaluated at all."""
        return bool(self._admin_token)

    @property
    def basic_enabled(self) -> bool:
        """Whether basic-auth admin calls (token minting) are configured."""
        return bool(self._admin_user and self._admin_password)

    async def _request(self, method: str, path: str, *, sudo: Optional[str] = None,
                       json: Any = None, basic: bool = False,
                       params: Optional[dict] = None) -> "tuple[int, Any]":
        """One admin request -> ``(status, body)``. Transport errors raise
        :class:`ForgejoUnavailable` carrying only the exception type; bodies
        (which may echo tokens) are never logged here."""
        if basic:
            auth, headers = (self._admin_user, self._admin_password), {}
        else:
            auth, headers = None, {"Authorization": f"token {self._admin_token}"}
        if sudo:
            headers["Sudo"] = sudo
        try:
            async with httpx.AsyncClient(base_url=self._base_url, timeout=self._timeout) as c:
                resp = await c.request(method, f"/api/v1{path}", headers=headers,
                                       auth=auth, json=json, params=params)
        except Exception as e:
            raise ForgejoUnavailable(f"{method} {path.split('?')[0]} failed: {type(e).__name__}") from e
        is_json = resp.headers.get("content-type", "").startswith("application/json")
        try:
            body = resp.json() if is_json else resp.text
        except ValueError:
            body = None
        return resp.status_code, body

    async def _get_json(self, path: str, sudo: "str | None" = None):
        headers = {"Authorization": f"token {self._admin_token}"}
        if sudo:
            headers["Sudo"] = sudo
        async with httpx.AsyncClient(base_url=self._base_url, timeout=self._timeout) as c:
            resp = await c.request("GET", f"/api/v1{path}", headers=headers)
        return resp.status_code, (
            resp.json()
            if resp.headers.get("content-type", "").startswith("application/json")
            else resp.text
        )

    async def _get_all_pages(self, path: str, sudo: "str | None" = None,
                             *, missing_ok: bool = False) -> "list[dict] | None":
        """Every item of a paginated Forgejo list endpoint.

        Returns ``None`` when ``missing_ok`` and Forgejo answers 403/404 on the
        first page (unknown Sudo user / no admin rights). Any other non-200 or
        transport error raises :class:`ForgejoUnavailable` with the status only
        (the Forgejo body may echo the admin user, so it is never forwarded).
        """
        items: list[dict] = []
        seen: set[str] = set()
        for page in range(1, _ORG_MAX_PAGES + 1):
            try:
                status, body = await self._get_json(
                    f"{path}?page={page}&limit={_ORG_PAGE_LIMIT}", sudo=sudo)
            except Exception as e:
                raise ForgejoUnavailable(f"GET {path} failed: {type(e).__name__}") from e
            if status in (403, 404) and missing_ok and page == 1:
                return None
            if status != 200 or not isinstance(body, list):
                raise ForgejoUnavailable(f"GET {path} returned HTTP {status}")
            fresh = [o for o in body if isinstance(o, dict)
                     and _org_key(o) and _org_key(o) not in seen]
            if not fresh:
                return items
            seen.update(_org_key(o) for o in fresh)
            items.extend(fresh)
        logger.warning("GET %s: stopped after %d pages; listing truncated", path, _ORG_MAX_PAGES)
        return items

    async def list_user_orgs(self, username: str) -> "list[dict]":
        """Orgs ``username`` belongs to (``GET /user/orgs`` impersonated via
        ``Sudo``). An unknown shadow user (403/404) has none — fail closed."""
        if not (self.enabled and username):
            return []
        return await self._get_all_pages("/user/orgs", sudo=username, missing_ok=True) or []

    async def list_org_repos(self, org: str, sudo: "str | None" = None) -> "list[dict]":
        """Repositories of ``org`` (``GET /orgs/{org}/repos``). With ``sudo`` the
        listing is impersonated, so only repos that user can see come back;
        without it the admin token sees all. Unknown org/user (403/404) -> []."""
        if not (self.enabled and org):
            return []
        return await self._get_all_pages(f"/orgs/{org}/repos", sudo=sudo, missing_ok=True) or []

    async def list_all_orgs(self) -> "list[dict]":
        """Every org (admin token). Falls back to ``GET /orgs`` when the admin
        listing is refused, which an admin token also sees in full."""
        if not self.enabled:
            return []
        orgs = await self._get_all_pages("/admin/orgs", missing_ok=True)
        if orgs is None:
            orgs = await self._get_all_pages("/orgs") or []
        return orgs

    async def is_org_owner(self, org: str, username: str) -> bool:
        """True iff ``username`` is in ``org``'s built-in ``Owners`` team."""
        if not (self.enabled and org and username):
            return False
        try:
            teams = await self._get_all_pages(f"/orgs/{org}/teams", missing_ok=True) or []
            owners = next((t for t in teams if t.get("name") == "Owners"), None)
            if not owners:
                return False
            # Asked of this person: the list of members comes in pages (CAT-422).
            mstatus, _ = await self._get_json(f"/teams/{owners['id']}/members/{username}")
            return mstatus == 200
        except Exception as e:  # fail-closed
            logger.warning("is_org_owner(%s, %s) failed: %s", org, username, e)
            return False

    async def repo_is_gone(self, owner: str, repo: str) -> bool:
        """True only when Forgejo says, to the admin token, that there is no such
        repository. A renamed one answers with a redirect and is not gone."""
        if not self.enabled:
            return False
        try:
            status, _ = await self._get_json(f"/repos/{owner}/{repo}")
            return status == 404
        except Exception as e:  # fail-closed
            logger.warning("repo_is_gone(%s/%s) failed: %s", owner, repo, type(e).__name__)
            return False

    async def has_repo_admin(self, owner: str, repo: str, username: str) -> bool:
        """True iff ``username`` has admin on ``owner/repo`` (Forgejo's
        per-user ``.permissions.admin``, read by impersonating the user)."""
        if not (self.enabled and owner and repo and username):
            return False
        try:
            status, body = await self._get_json(
                f"/repos/{owner}/{repo}", sudo=username
            )
            if status != 200 or not isinstance(body, dict):
                return False
            return bool((body.get("permissions") or {}).get("admin"))
        except Exception as e:  # fail-closed
            logger.warning(
                "has_repo_admin(%s/%s, %s) failed: %s", owner, repo, username, e
            )
            return False


    # ── writes (Foundry MCP Phase 3; PAIRED with the portal BFF) ─────────

    async def ensure_user(self, username: str, email: str) -> bool:
        """Ensure ``username``'s shadow user exists; True iff it is active AND
        belongs to ``email`` (a colliding shadow name or an org is refused).

        PAIRED with services/workspaces/app/sync.py ``ensure_user``: a missing
        user is created via ``POST /admin/users`` with a random throwaway
        password (sign-in happens via forward-auth). An existing SUSPENDED user
        is never reactivated here (that is the identity sync's decision)."""
        status, body = await self._request("GET", f"/users/{username}")
        if status == 200 and isinstance(body, dict):
            return _same_identity(body, email)
        if status != 404:
            raise ForgejoUnavailable(f"GET /users returned HTTP {status}")
        created, _ = await self._request("POST", "/admin/users", json={
            "username": username, "email": email, "full_name": email.split("@")[0],
            "password": secrets.token_urlsafe(24) + "aA1!", "must_change_password": False})
        if created not in (201, 422):
            raise ForgejoUnavailable(f"POST /admin/users returned HTTP {created}")
        if created == 422:  # raced another creator, or the email is taken
            again, body = await self._request("GET", f"/users/{username}")
            return again == 200 and isinstance(body, dict) and _same_identity(body, email)
        await self._request("PATCH", f"/admin/users/{username}",
                            json={"active": True, "prohibit_login": False})
        return True

    async def is_same_person(self, username: str, email: str) -> bool:
        """Does the shadow user ``username`` belong to ``email``, and is it
        active? Usernames come from the part before the ``@``, so two people
        can share one. Creates nothing; fails closed (CAT-399)."""
        if not (self.enabled and username and email):
            return False
        try:
            status, body = await self._get_json(f"/users/{username}")
            return status == 200 and isinstance(body, dict) and _same_identity(body, email)
        except Exception as e:  # fail closed
            logger.warning("identity check of %s failed: %s", username, type(e).__name__)
            return False

    async def name_taken(self, name: str) -> bool:
        """Can no organization get this name? People and organizations share one
        namespace. Asked before a creator's account is made (CAT-421)."""
        if name in _RESERVED_FORGE_NAMES:
            return True
        status, _ = await self._request("GET", f"/users/{name}")
        if status not in (200, 404):
            raise ForgejoUnavailable(f"GET /users returned HTTP {status}")
        return status == 200

    async def create_org(self, org: str, creator: str) -> int:
        """``POST /orgs`` impersonating ``creator`` (who lands in Owners); status."""
        status, _ = await self._request("POST", "/orgs", sudo=creator, json={"username": org})
        return status

    async def create_members_team(self, org: str, creator: str) -> int:
        """The base write-level ``members`` team (see MEMBERS_TEAM); status."""
        status, _ = await self._request("POST", f"/orgs/{org}/teams", sudo=creator,
                                        json=dict(MEMBERS_TEAM))
        return status

    async def create_org_repo(self, org: str, sudo: str, *, name: str, private: bool,
                              description: str) -> "tuple[int, Any]":
        """Impersonated repo create (auto_init, default branch ``main``)."""
        return await self._request("POST", f"/orgs/{org}/repos", sudo=sudo, json={
            "name": name, "private": private, "description": description,
            "auto_init": True, "default_branch": "main"})

    async def get_file_sha(self, owner: str, repo: str, path: str, branch: str,
                           sudo: str) -> "tuple[int, Optional[str]]":
        """``(status, blob sha)`` of ``path`` on ``branch`` (sha None unless a file)."""
        status, body = await self._request(
            "GET", f"/repos/{owner}/{repo}/contents/{quote(path, safe='/')}",
            sudo=sudo, params={"ref": branch})
        sha = body.get("sha") if status == 200 and isinstance(body, dict) else None
        return status, (str(sha) if sha else None)

    async def change_files(self, owner: str, repo: str, sudo: str,
                           change: dict) -> "tuple[int, Any]":
        """``POST /repos/{o}/{r}/contents``: several file operations, ONE commit."""
        return await self._request("POST", f"/repos/{owner}/{repo}/contents",
                                   sudo=sudo, json=change)

    # ── clone tokens (WS b4378503; basic auth) ──────────────────────────

    async def mint_token(self, username: str, *, prefix: str, scopes: "list[str]",
                         now: Optional[datetime] = None) -> "Optional[tuple[int, str]]":
        """Mint a ``<prefix><stamp>-<rand>`` token with ``scopes`` for ``username``
        -> ``(id, token)``; None if not configured or refused. The token is
        returned to the caller only, never logged."""
        if not (self.basic_enabled and username):
            return None
        # Forgejo token names are unique per user: a random tail lets two
        # mints happen in the same second.
        stamp = (now or datetime.now(timezone.utc)).strftime(_STAMP_FMT)
        name = f"{prefix}{stamp}-{secrets.token_hex(3)}"
        status, body = await self._request(
            "POST", f"/users/{username}/tokens", basic=True,
            json={"name": name, "scopes": list(scopes)})
        token = body.get("sha1") if status == 201 and isinstance(body, dict) else None
        if not token:
            logger.warning("%s token mint for %s -> HTTP %s", prefix.rstrip("-"), username, status)
            return None
        token_id = body.get("id")
        return (int(token_id) if isinstance(token_id, int) else -1, str(token))

    async def delete_token(self, username: str, token_id: int) -> bool:
        """Revoke one of ``username``'s tokens (basic auth). True on 204."""
        if not (self.basic_enabled and username) or token_id is None or token_id < 0:
            return False
        status, _ = await self._request("DELETE", f"/users/{username}/tokens/{token_id}", basic=True)
        return status == 204

    async def prune_clone_tokens(self, username: str, max_age: timedelta,
                                 now: Optional[datetime] = None) -> int:
        """Delete ``username``'s clone, push and deploy tokens older than ``max_age``."""
        if not (self.basic_enabled and username):
            return 0
        status, body = await self._request("GET", f"/users/{username}/tokens", basic=True)
        if status != 200 or not isinstance(body, list):
            return 0
        cutoff = (now or datetime.now(timezone.utc)) - max_age
        stale = [t.get("id") for t in body
                 if isinstance(t, dict) and _clone_token_issued(t.get("name"), cutoff)]
        pruned = 0
        for token_id in stale:
            dstatus, _ = await self._request(
                "DELETE", f"/users/{username}/tokens/{token_id}", basic=True)
            pruned += dstatus == 204
        return pruned


async def own_username(forgejo: Any, email: "str | None") -> str:
    """The derived username of ``email`` if the git account under it is that
    person's, else "" (CAT-421). Fails closed."""
    username = forgejo_username_for(email or "")
    return username if username and await forgejo.is_same_person(username, email) else ""


def _same_identity(user: dict, email: str) -> bool:
    """Is the Forgejo account ``user`` the active shadow of ``email``?

    Shadow usernames are derived from the email localpart, so ``a.b@x`` and
    ``a-b@y`` collide on ``a-b``; an org also answers ``GET /users/{name}``.
    Only an account whose email is the caller's (case-insensitive) counts
    (security review 2026-11-07) — anything else is "no identity" (403)."""
    same_email = str(user.get("email") or "").strip().lower() == (email or "").strip().lower()
    active = bool(user.get("active", True)) and not bool(user.get("prohibit_login"))
    return same_email and active


def _clone_token_issued(name: Any, cutoff: datetime) -> bool:
    """True iff ``name`` is a compute-managed (clone, push or deploy) token whose stamp
    is before ``cutoff``."""
    name = str(name or "")
    prefix = next((p for p in _MANAGED_TOKEN_PREFIXES if name.startswith(p)), None)
    if prefix is None:
        return False
    stamp = name[len(prefix):][:_STAMP_LEN]
    try:
        issued = datetime.strptime(stamp, _STAMP_FMT)
    except ValueError:
        return False
    return issued.replace(tzinfo=timezone.utc) < cutoff


def _org_key(org: dict) -> str:
    """An org object's login (Forgejo emits ``username``; older ``name``)."""
    return str(org.get("username") or org.get("name") or "")


def split_project_ref(scope_ref: str) -> "tuple[str, str]":
    """Split a project scope_ref ``{workspace}/{project}`` into (org, repo)."""
    parts = (scope_ref or "").split("/", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ValueError(f"invalid project scope_ref: {scope_ref!r}")
    return parts[0], parts[1]


async def authorize_scope(
    user: CurrentUser,
    scope_level: EnvScopeLevel,
    scope_ref: "str | None",
    forgejo: ForgejoAuthz,
) -> bool:
    """Return True iff ``user`` may administer env vars at the given scope,
    honoring downward reach. Never grants upward.
    """
    if getattr(user, "is_super_admin", False):
        return True  # platform admin reaches everything

    if scope_level == EnvScopeLevel.PLATFORM:
        return False  # only super-admins administer the platform tier

    username = await own_username(forgejo, getattr(user, "email", ""))
    if not username:
        return False

    if scope_level == EnvScopeLevel.WORKSPACE:
        return await forgejo.is_org_owner(scope_ref or "", username)

    if scope_level == EnvScopeLevel.PROJECT:
        try:
            org, repo = split_project_ref(scope_ref or "")
        except ValueError:
            return False
        # downward reach: a workspace (org) owner administers all its projects
        if await forgejo.is_org_owner(org, username):
            return True
        return await forgejo.has_repo_admin(org, repo, username)

    return False
