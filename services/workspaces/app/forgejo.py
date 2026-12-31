from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import HTTPException


@dataclass
class ForgejoResponse:
    status_code: int
    body: Any


def has_email(account: dict, email: str) -> bool:
    return str(account.get("email") or "").strip().lower() == email.strip().lower()


class ForgejoClient:
    """Admin-token client that impersonates users per request via Sudo.

    The admin token lives only here; nothing from this class is ever
    serialized into API responses.
    """

    def __init__(self, base_url: str, admin_token: str,
                 admin_user: str = "", admin_password: str = ""):
        self._base_url = base_url.rstrip("/")
        self._admin_token = admin_token
        # Basic-auth credential: ONLY for endpoints that reject token auth
        # (PAT minting — spike/FINDINGS.md §3). Never serialized.
        self._admin_user = admin_user
        self._admin_password = admin_password
        self._http = httpx.AsyncClient(base_url=self._base_url, timeout=30)

    async def aclose(self):
        await self._http.aclose()

    async def _request(self, method: str, path: str, sudo: str | None = None,
                       params: dict | None = None) -> ForgejoResponse:
        headers = {"Authorization": f"token {self._admin_token}"}
        if sudo:
            headers["Sudo"] = sudo
        resp = await self._http.request(method, f"/api/v1{path}", headers=headers, params=params)
        content_type = resp.headers.get("content-type", "")
        body = resp.json() if content_type.startswith("application/json") else resp.text
        return ForgejoResponse(status_code=resp.status_code, body=body)

    async def _get_ok(self, path: str, sudo: str, params: dict | None = None) -> Any:
        resp = await self._request("GET", path, sudo=sudo, params=params)
        if resp.status_code == 404:
            raise HTTPException(status_code=404, detail="not found")
        if resp.status_code == 403:
            raise HTTPException(status_code=403, detail="forbidden")
        if resp.status_code >= 400:
            raise HTTPException(status_code=502, detail=f"forge error {resp.status_code}")
        return resp.body

    async def list_orgs(self, sudo: str) -> Any:
        return await self._get_ok("/user/orgs", sudo)

    async def list_repos(self, org: str, sudo: str) -> Any:
        return await self._get_ok(f"/orgs/{org}/repos", sudo)

    async def resolve_ref(self, owner: str, repo: str, ref: str, sudo: str) -> str:
        body = await self._get_ok(f"/repos/{owner}/{repo}/branches/{ref}", sudo)
        sha = body.get("commit", {}).get("id")
        if not sha:
            raise HTTPException(status_code=404, detail="ref not found")
        return sha

    async def get_tree(self, owner: str, repo: str, sha: str, sudo: str,
                       recursive: bool = True) -> Any:
        params = {"recursive": "true"} if recursive else None
        return await self._get_ok(f"/repos/{owner}/{repo}/git/trees/{sha}", sudo, params)

    async def get_readme(self, owner: str, repo: str, ref: str, sudo: str) -> Any:
        return await self._get_ok(f"/repos/{owner}/{repo}/contents/README.md", sudo, {"ref": ref})

    async def get_raw(self, owner: str, repo: str, path: str, ref: str, sudo: str) -> Any:
        return await self._get_ok(f"/repos/{owner}/{repo}/raw/{path}", sudo, {"ref": ref})

    async def list_commits(self, owner: str, repo: str, sudo: str,
                           page: int = 1, limit: int = 30, path: str | None = None) -> Any:
        params: dict[str, Any] = {"page": page, "limit": limit}
        if path:
            params["path"] = path
        return await self._get_ok(f"/repos/{owner}/{repo}/commits", sudo, params)

    async def get_commit_diff(self, owner: str, repo: str, sha: str, sudo: str) -> str:
        return await self._get_ok(f"/repos/{owner}/{repo}/git/commits/{sha}.diff", sudo)

    async def list_branches(self, owner: str, repo: str, sudo: str) -> Any:
        return await self._get_ok(f"/repos/{owner}/{repo}/branches", sudo)

    async def delete_repo(self, owner: str, repo: str, sudo: str) -> ForgejoResponse:
        return await self.sudo("DELETE", f"/repos/{owner}/{repo}", sudo)

    async def rename_repo(self, owner: str, repo: str, new_name: str, sudo: str) -> ForgejoResponse:
        return await self.sudo("PATCH", f"/repos/{owner}/{repo}", sudo, json={"name": new_name})

    async def delete_org(self, org: str, sudo: str) -> ForgejoResponse:
        return await self.sudo("DELETE", f"/orgs/{org}", sudo)

    async def list_org_repos(self, org: str, sudo: str) -> Any:
        """Every one: deleting a Workspace works through this list."""
        repos: list = []
        for page in range(1, 41):
            batch = await self._get_ok(f"/orgs/{org}/repos", sudo, {"page": page, "limit": 50})
            repos.extend(batch)
            if len(batch) < 50:
                break
        return repos

    # ── membership / collaborators (admin, since the sync owns forge state) ──

    async def _admin_list(self, path: str) -> list:
        """Every page (CAT-422), or nothing when the forge gives no answer."""
        try:
            return await self._admin_paginated(path)
        except HTTPException:
            return []

    async def org_teams(self, org: str) -> Any:
        return await self._admin_list(f"/orgs/{org}/teams")

    async def _admin_says_yes(self, path: str, yes: int) -> bool:
        """``yes`` or 404 to an admin-token read; anything else is no answer."""
        resp = await self.admin("GET", path)
        if resp.status_code not in (yes, 404):
            raise HTTPException(status_code=502, detail=f"forge error {resp.status_code}")
        return resp.status_code == yes

    async def org_exists(self, org: str) -> bool:
        return await self._admin_says_yes(f"/orgs/{org}", 200)

    async def is_org_member(self, org: str, username: str) -> bool:
        """Owners included."""
        return await self._admin_says_yes(f"/orgs/{org}/members/{username}", 204)

    async def account(self, name: str) -> dict | None:
        """The git account or organization called ``name``; both share one namespace."""
        resp = await self.admin("GET", f"/users/{name}")
        if resp.status_code not in (200, 404):
            raise HTTPException(status_code=502, detail=f"forge error {resp.status_code}")
        return resp.body if resp.status_code == 200 else None

    async def is_account_of(self, username: str, email: str) -> bool:
        """Is this the active git account of ``email``? Usernames come from the
        part before the ``@``, so two people can derive the same one.
        PAIRED with core/compute/forgejo_authz.py ``is_same_person``."""
        account = await self.account(username) or {}
        return (has_email(account, email)
                and bool(account.get("active", True)) and not account.get("prohibit_login"))

    async def org_members(self, org: str) -> Any:
        return await self._admin_list(f"/orgs/{org}/members")

    async def team_members(self, team_id: int) -> Any:
        return await self._admin_list(f"/teams/{team_id}/members")

    async def is_team_member(self, team_id: int, username: str) -> bool:
        return await self._admin_says_yes(f"/teams/{team_id}/members/{username}", 200)

    async def add_team_member(self, team_id: int, username: str) -> ForgejoResponse:
        return await self.admin("PUT", f"/teams/{team_id}/members/{username}")

    async def remove_team_member(self, team_id: int, username: str) -> ForgejoResponse:
        return await self.admin("DELETE", f"/teams/{team_id}/members/{username}")

    async def list_collaborators(self, owner: str, repo: str, sudo: str) -> Any:
        return await self._get_ok(f"/repos/{owner}/{repo}/collaborators", sudo)

    async def is_repo_admin(self, owner: str, repo: str, sudo: str) -> bool:
        """404 when ``sudo`` cannot see the repository."""
        body = await self._get_ok(f"/repos/{owner}/{repo}", sudo)
        return bool((body.get("permissions") or {}).get("admin"))

    async def add_collaborator(self, owner: str, repo: str, username: str,
                               permission: str, sudo: str) -> ForgejoResponse:
        return await self.sudo("PUT", f"/repos/{owner}/{repo}/collaborators/{username}",
                               sudo, json={"permission": permission})

    async def remove_collaborator(self, owner: str, repo: str, username: str,
                                  sudo: str) -> ForgejoResponse:
        return await self.sudo("DELETE", f"/repos/{owner}/{repo}/collaborators/{username}", sudo)

    async def get_file_sha(self, owner: str, repo: str, path: str, ref: str,
                           sudo: str) -> str | None:
        """The blob SHA of a file (needed to update it), or None if absent."""
        resp = await self.sudo("GET", f"/repos/{owner}/{repo}/contents/{path}",
                               sudo, params={"ref": ref})
        if resp.status_code == 200 and isinstance(resp.body, dict):
            return resp.body.get("sha")
        return None

    async def put_file(self, owner: str, repo: str, path: str, *, content_b64: str,
                       message: str, branch: str, sudo: str,
                       sha: str | None = None) -> ForgejoResponse:
        """Create (POST) or update (PUT, with sha) a file. Impersonated, so
        Forgejo enforces the user's write permission on the repo."""
        method = "PUT" if sha else "POST"
        payload: dict[str, Any] = {
            "content": content_b64, "message": message, "branch": branch,
        }
        if sha:
            payload["sha"] = sha
        return await self.sudo(method, f"/repos/{owner}/{repo}/contents/{path}",
                               sudo, json=payload)


    # ── Admin fleet reads (Git settings page) ───────────────────────────

    async def _admin_paginated(self, path: str, page_size: int = 50,
                               max_pages: int = 40) -> list:
        """Collect every page of an admin-token list endpoint."""
        out: list = []
        for page in range(1, max_pages + 1):
            resp = await self.admin("GET", path,
                                    params={"page": page, "limit": page_size})
            if resp.status_code >= 400:
                raise HTTPException(status_code=502,
                                    detail=f"forge error {resp.status_code}")
            batch = resp.body if isinstance(resp.body, list) else []
            out.extend(batch)
            if len(batch) < page_size:
                break
        return out

    async def list_all_orgs(self) -> list:
        """Every organization on the forge (admin token, no Sudo)."""
        return await self._admin_paginated("/admin/orgs")

    async def list_all_org_repos(self, org: str) -> list:
        """Every repo in an org as the admin — includes ``size`` (KiB) and
        ``updated_at`` (last push/activity), which the Sudo reads drop."""
        return await self._admin_paginated(f"/orgs/{org}/repos")

    async def version(self) -> str | None:
        resp = await self.admin("GET", "/version")
        if resp.status_code == 200 and isinstance(resp.body, dict):
            return resp.body.get("version")
        return None

    # ── Admin / sync surface (no Sudo — acts as the admin) ──────────────

    async def admin(self, method: str, path: str, json: dict | None = None,
                    params: dict | None = None) -> ForgejoResponse:
        headers = {"Authorization": f"token {self._admin_token}"}
        resp = await self._http.request(method, f"/api/v1{path}", headers=headers,
                                        params=params, json=json)
        content_type = resp.headers.get("content-type", "")
        body = resp.json() if content_type.startswith("application/json") else resp.text
        return ForgejoResponse(status_code=resp.status_code, body=body)

    async def admin_basic(self, method: str, path: str,
                          json: dict | None = None) -> ForgejoResponse:
        """Basic-auth admin request — required for token management."""
        resp = await self._http.request(
            method, f"/api/v1{path}",
            auth=(self._admin_user, self._admin_password), json=json,
        )
        content_type = resp.headers.get("content-type", "")
        body = resp.json() if content_type.startswith("application/json") else resp.text
        return ForgejoResponse(status_code=resp.status_code, body=body)

    async def sudo(self, method: str, path: str, sudo: str,
                   json: dict | None = None, params: dict | None = None) -> ForgejoResponse:
        headers = {"Authorization": f"token {self._admin_token}", "Sudo": sudo}
        resp = await self._http.request(method, f"/api/v1{path}", headers=headers,
                                        params=params, json=json)
        content_type = resp.headers.get("content-type", "")
        body = resp.json() if content_type.startswith("application/json") else resp.text
        return ForgejoResponse(status_code=resp.status_code, body=body)
