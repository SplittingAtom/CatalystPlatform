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

    Construct with ``base_url`` + ``admin_token``. Every method fails closed.
    """

    def __init__(self, base_url: str, admin_token: str, *, timeout: float = 10.0):
        self._base_url = base_url.rstrip("/")
        self._admin_token = admin_token
        self._timeout = timeout

    @property
    def enabled(self) -> bool:
        """Whether Forgejo-backed tiers can be evaluated at all."""
        return bool(self._admin_token)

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
            status, teams = await self._get_json(f"/orgs/{org}/teams")
            if status != 200 or not isinstance(teams, list):
                return False
            owners = next((t for t in teams if t.get("name") == "Owners"), None)
            if not owners:
                return False
            mstatus, members = await self._get_json(f"/teams/{owners['id']}/members")
            if mstatus != 200 or not isinstance(members, list):
                return False
            return any(m.get("login") == username for m in members)
        except Exception as e:  # fail-closed
            logger.warning("is_org_owner(%s, %s) failed: %s", org, username, e)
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

    username = forgejo_username_for(getattr(user, "email", "") or "")
    if not username:
        return False

    if scope_level == EnvScopeLevel.PLATFORM:
        return False  # only super-admins administer the platform tier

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
