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

from core.compute.forgejo_authz import ForgejoAuthz, forgejo_username_for

logger = logging.getLogger(__name__)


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

    async def fetch_raw(self, path: str, *, max_bytes: int) -> bytes:
        """Raw-bytes GET against Forgejo with the admin token (repo raw files
        auto-resolve LFS pointers; also serves generic packages). Size-capped."""
        import httpx

        headers = {"Authorization": f"token {self._admin_token}"}
        async with httpx.AsyncClient(
                base_url=self._base_url, timeout=120,
                follow_redirects=True) as client:
            async with client.stream("GET", path, headers=headers) as resp:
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
    if getattr(user, "is_super_admin", False):
        return True
    username = forgejo_username_for(getattr(user, "email", "") or "")
    if not username:
        return False
    if write:
        return await authz.can_deploy(workspace, project, username)
    return await authz.can_read(workspace, project, username)
