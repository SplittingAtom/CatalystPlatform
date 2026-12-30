"""Serving-owned authorization (compute precedent: the service owns ALL its
authz decisions; the BFF proxies without branching).

Grants, resolved against Forgejo (fail-closed):
  * read (list/get models, view deployment)  -> repo visible to the user
  * deploy (register/version/deploy/keys)    -> repo write (push) or admin
  * workspace admin (public-mode confirm)    -> org Owners team
Platform super-admins pass every check without touching Forgejo.
"""

from __future__ import annotations

import logging
import re
from urllib.parse import quote, unquote, urlencode

from core.compute.forgejo_authz import ForgejoAuthz, forgejo_username_for

logger = logging.getLogger(__name__)

# Forgejo owner and repository names. ``.`` and ``..`` also match, so callers
# go through is_forge_name / forge_path, which refuse them.
_NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,100}")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_SHA_RE = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")


class ForgePathError(Exception):
    """A caller-supplied path that could leave the place it was scoped to."""


def is_forge_name(name: str) -> bool:
    return bool(_NAME_RE.fullmatch(name)) and name not in (".", "..")


def check_forge_segment(segment: str) -> str:
    """Refuse a URL path segment that is empty, is ``.``/``..``, or hides a
    separator, at any depth of percent-encoding.

    httpx collapses dot segments BEFORE sending, so ``mine/raw/../../theirs``
    is a request for someone else's repo (CAT-382)."""
    seen, current = None, segment
    while current != seen:
        if (current in ("", ".", "..") or "/" in current or "\\" in current
                or _CONTROL_RE.search(current)):
            raise ForgePathError(
                "path must be relative, without empty, '.' or '..' segments")
        seen, current = current, unquote(current)
    return segment


def check_forge_ref(ref: str) -> str:
    """A branch, tag or sha; git itself forbids ``..`` in ref names."""
    for segment in ref.split("/"):
        check_forge_segment(segment)
    if ".." in unquote(ref):
        raise ForgePathError("ref is not a valid branch, tag or sha")
    return ref


def forge_path(*segments: str) -> str:
    """An absolute URL path from single segments, each checked and encoded."""
    return "/" + "/".join(quote(check_forge_segment(s), safe="") for s in segments)


class ServingAuthz(ForgejoAuthz):

    async def _repo_permissions(self, owner: str, repo: str, username: str) -> dict:
        """The user's effective permissions on a repo (via admin-token Sudo
        impersonation). Empty dict = no access or Forgejo error (fail-closed)."""
        if not (self.enabled and owner and repo and username):
            return {}
        try:
            status, body = await self._get_json(f"/repos/{owner}/{repo}", sudo=username)
            if status != 200 or not isinstance(body, dict):
                return {}
            perms = body.get("permissions") or {}
            return perms if isinstance(perms, dict) else {}
        except Exception as e:
            logger.warning("repo permissions(%s/%s, %s) failed: %s",
                           owner, repo, username, e)
            return {}

    async def fetch_repo_file(self, owner: str, repo: str, path: str, *,
                              username: str, ref: str = "", max_bytes: int) -> bytes:
        """Raw bytes of one repo file (LFS pointers auto-resolve), read AS
        ``username`` (``Sudo``), so Forgejo applies the caller's own rights."""
        url = forge_path("api", "v1", "repos", owner, repo, "raw", *path.split("/"))
        if ref:
            check_forge_ref(ref)
        return await self._fetch_raw(url, sudo=self._caller(username),
                                     params={"ref": ref} if ref else None,
                                     max_bytes=max_bytes)

    async def resolve_commit(self, owner: str, repo: str, *, username: str,
                             ref: str = "") -> str:
        """The full sha ``ref`` (a branch, tag or sha; empty = the default
        branch) points at, asked AS ``username`` (CAT-392). Goes through the
        commit list because its ``sha`` parameter takes any of the three and a
        ref with ``/`` in it needs no path segment."""
        if ref:
            check_forge_ref(ref)
        path = forge_path("repos", owner, repo, "commits") + "?" + urlencode({
            **({"sha": ref} if ref else {}), "limit": 1, "stat": "false",
            "verification": "false", "files": "false"})
        status, body = await self._get_json(path, sudo=self._caller(username))
        sha = body[0].get("sha") if (
            status == 200 and isinstance(body, list) and body
            and isinstance(body[0], dict)) else None
        if not (isinstance(sha, str) and _SHA_RE.fullmatch(sha)):
            raise FileNotFoundError(
                f"Forgejo returned {status} for commit '{ref or 'default branch'}'")
        return sha

    async def fetch_package_file(self, owner: str, package: str, version: str,
                                 filename: str, *, username: str, max_bytes: int) -> bytes:
        """One file of a generic package ``username`` may read.

        Forgejo honours ``Sudo`` under ``/api/v1`` only: the package registry
        ignores it and would answer with the admin's rights. So the caller's
        access is asked of ``/api/v1`` first, and only then is the file
        downloaded with the admin token."""
        url = forge_path("api", "packages", owner, "generic", package, version, filename)
        lookup = forge_path("packages", owner, "generic", package, version)
        status, _ = await self._get_json(lookup, sudo=self._caller(username))
        if status != 200:
            raise FileNotFoundError(f"Forgejo returned {status} for {url}")
        return await self._fetch_raw(url, max_bytes=max_bytes)

    @staticmethod
    def _caller(username: str) -> str:
        """Never fall back to the bare admin token when there is no caller."""
        if not username:
            raise FileNotFoundError("no Forgejo identity for this caller")
        return username

    async def _fetch_raw(self, path: str, *, max_bytes: int, sudo: "str | None" = None,
                         params: "dict | None" = None) -> bytes:
        """Size-capped GET. ``path`` must come from :func:`forge_path`; without
        ``sudo`` the request carries the admin's rights."""
        import httpx

        headers = {"Authorization": f"token {self._admin_token}"}
        if sudo:
            headers["Sudo"] = sudo
        async with httpx.AsyncClient(
                base_url=self._base_url, timeout=120,
                follow_redirects=True) as client:
            async with client.stream("GET", path, headers=headers, params=params) as resp:
                if resp.status_code != 200:
                    raise FileNotFoundError(
                        f"Forgejo returned {resp.status_code} for {path}")
                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError(
                            f"artifact exceeds the {max_bytes // (1024*1024)} MB limit")
                    chunks.append(chunk)
                return b"".join(chunks)

    async def can_read(self, owner: str, repo: str, username: str) -> bool:
        perms = await self._repo_permissions(owner, repo, username)
        return bool(perms.get("pull") or perms.get("push") or perms.get("admin"))

    async def can_deploy(self, owner: str, repo: str, username: str) -> bool:
        perms = await self._repo_permissions(owner, repo, username)
        return bool(perms.get("push") or perms.get("admin"))


async def check_project_access(
    authz: ServingAuthz, user, workspace: str, project: str, *, write: bool,
) -> bool:
    """True iff ``user`` may read (or deploy to, with write=True) the project."""
    if not (is_forge_name(workspace) and is_forge_name(project)):
        return False
    if getattr(user, "is_super_admin", False):
        return True
    username = forgejo_username_for(getattr(user, "email", "") or "")
    if not username:
        return False
    if write:
        return await authz.can_deploy(workspace, project, username)
    return await authz.can_read(workspace, project, username)
