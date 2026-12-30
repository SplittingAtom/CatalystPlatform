"""One-way Catalyst → Forgejo identity sync (identity ADR).

Catalyst (GoTrue + GBAC) is the source of truth; Forgejo users/orgs/teams
are shadows managed exclusively through the admin API. Nothing here ever
writes back to Catalyst.

Covers: shadow user ensure/suspend, Workspace→org (+ base teams), SSH key
provisioning, managed per-user PATs (name-encoded issue date, pruned after
``managed_pat_max_age_days``), and the reconciliation pass that detects and
repairs drift.
"""

import logging
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from .auth import forgejo_username_for
from .forgejo import ForgejoClient, has_email
from .identity_db import IdentityDB

logger = logging.getLogger(__name__)

MANAGED_PAT_SCOPES = ["write:repository", "read:user", "write:package"]


class ForgeSync:
    def __init__(self, forgejo: ForgejoClient, identity: IdentityDB,
                 pat_prefix: str = "catalyst-managed-", pat_max_age_days: int = 30):
        self._forgejo = forgejo
        self._identity = identity
        self._pat_prefix = pat_prefix
        self._pat_max_age = timedelta(days=pat_max_age_days)

    # ── shadow users ────────────────────────────────────────────────────

    async def own_account(self, email: str) -> dict | None:
        """The git account of ``email``, None when there is none yet. Two people
        can derive the same username: another person's account is refused."""
        username = forgejo_username_for(email)
        account = await self._forgejo.account(username)
        if account is not None and not has_email(account, email):
            raise HTTPException(status_code=409, detail=(
                f"the git name '{username}' already belongs to another account, so "
                f"{email} cannot use it; ask an administrator"))
        return account

    async def ensure_user(self, email: str, display_name: str, active: bool) -> str:
        """Ensure the shadow user exists and matches active state. Returns username;
        409 when the account under that name is not this person's.

        PAIRED with core/compute/forgejo_authz.py ``ForgejoAuthz.ensure_user``
        (compute's Foundry MCP write path) — keep the create semantics in sync."""
        username = forgejo_username_for(email)
        if await self.own_account(email) is None:
            created = await self._forgejo.admin("POST", "/admin/users", json={
                "username": username,
                "email": email,
                "full_name": display_name,
                # random throwaway — sign-in happens via forward-auth headers
                "password": secrets.token_urlsafe(24) + "aA1!",
                "must_change_password": False,
            })
            if created.status_code not in (201, 422):
                raise HTTPException(status_code=502,
                                    detail=f"shadow user create failed ({created.status_code})")
            # 422: somebody was faster, or another account has this address.
            if created.status_code == 422 and await self.own_account(email) is None:
                raise HTTPException(status_code=409, detail=(
                    f"no git account could be created for {email}; "
                    "the address may be in use under another name"))
        await self.set_user_active(username, active)
        return username

    async def set_user_active(self, username: str, active: bool) -> None:
        """Suspend (never delete — identity ADR) or reactivate a shadow user."""
        resp = await self._forgejo.admin("PATCH", f"/admin/users/{username}", json={
            "active": active,
            "prohibit_login": not active,
        })
        if resp.status_code not in (200, 404):
            logger.warning("set_user_active(%s, %s) -> %s", username, active, resp.status_code)

    # ── Workspace = org ─────────────────────────────────────────────────

    async def ensure_workspace_org(self, org: str, creator_username: str) -> dict:
        """Create the Forgejo org for a Workspace (creator becomes Owner) and
        the base 'members' team GBAC roles map into.

        v1 GBAC mapping: creator → Owners; a write-level 'members' team is
        provisioned for group sync (full role→unit mapping arrives with the
        portal's workspace-membership UI).

        PAIRED with services/compute/foundry_write.py (``POST /foundry/workspaces``)
        and ``forgejo_authz.MEMBERS_TEAM`` — keep org/team semantics in sync.
        """
        created = await self._forgejo.sudo("POST", "/orgs", creator_username,
                                           json={"username": org})
        if created.status_code == 422:
            raise HTTPException(status_code=409, detail="workspace name already taken")
        if created.status_code != 201:
            raise HTTPException(status_code=502,
                                detail=f"org create failed ({created.status_code})")
        await self.create_members_team(org, creator_username)
        return {"org": org, "owner": creator_username, "teams": ["Owners", "members"]}

    async def create_members_team(self, org: str, owner_username: str) -> None:
        """The base ``members`` team, made as an Owner of ``org``. A failure is
        logged; the caller looks the team up when it needs it (a 422 is also
        the answer when somebody else has just made it)."""
        team = await self._forgejo.sudo("POST", f"/orgs/{org}/teams", owner_username, json={
            "name": "members",
            "permission": "write",
            "units": ["repo.code", "repo.releases", "repo.pulls", "repo.actions"],
        })
        if team.status_code != 201:
            logger.warning("members team create for %s -> %s", org, team.status_code)

    # ── credentials ─────────────────────────────────────────────────────

    async def add_ssh_key(self, username: str, title: str, key: str) -> dict:
        resp = await self._forgejo.admin("POST", f"/admin/users/{username}/keys", json={
            "title": title, "key": key,
        })
        if resp.status_code == 422:
            raise HTTPException(status_code=422, detail="invalid or duplicate SSH key")
        if resp.status_code != 201:
            raise HTTPException(status_code=502,
                                detail=f"key add failed ({resp.status_code})")
        return {"id": resp.body.get("id"), "title": title}

    async def mint_managed_pat(self, username: str) -> dict:
        """Mint a managed PAT (basic-auth path — token auth is rejected
        upstream). Name encodes the issue date for rotation."""
        name = f"{self._pat_prefix}{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
        resp = await self._forgejo.admin_basic(
            "POST", f"/users/{username}/tokens",
            json={"name": name, "scopes": MANAGED_PAT_SCOPES},
        )
        if resp.status_code != 201:
            raise HTTPException(status_code=502,
                                detail=f"PAT mint failed ({resp.status_code})")
        return {"name": name, "token": resp.body.get("sha1"),
                "scopes": MANAGED_PAT_SCOPES,
                "expires_note": f"rotated after {self._pat_max_age.days} days"}

    async def revoke_managed_pat(self, username: str, name: str) -> None:
        """Delete a PAT that was minted for nothing. A failure is logged: the
        rotation removes it later."""
        try:
            resp = await self._forgejo.admin_basic("DELETE", f"/users/{username}/tokens/{name}")
            if resp.status_code in (204, 404):
                return
            why = resp.status_code
        except Exception as e:
            why = type(e).__name__
        logger.warning("managed PAT %s of %s not revoked: %s", name, username, why)

    async def list_managed_pats(self, username: str) -> list[dict]:
        resp = await self._forgejo.admin_basic("GET", f"/users/{username}/tokens")
        if resp.status_code != 200:
            return []
        return [
            {"id": t.get("id"), "name": t.get("name")}
            for t in resp.body
            if str(t.get("name", "")).startswith(self._pat_prefix)
        ]

    async def _prune_expired_pats(self, username: str) -> int:
        pruned = 0
        cutoff = datetime.now(timezone.utc) - self._pat_max_age
        for token in await self.list_managed_pats(username):
            stamp = str(token["name"])[len(self._pat_prefix):]
            try:
                issued = datetime.strptime(stamp, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            if issued < cutoff:
                resp = await self._forgejo.admin_basic(
                    "DELETE", f"/users/{username}/tokens/{token['id']}")
                if resp.status_code == 204:
                    pruned += 1
        return pruned

    # ── reconciliation ──────────────────────────────────────────────────

    async def reconcile(self) -> dict:
        """Nightly / on-demand drift repair: every Catalyst user has a shadow
        with matching active state; expired managed PATs are pruned."""
        stats = {"users": 0, "created": 0, "suspended": 0, "reactivated": 0,
                 "pats_pruned": 0, "errors": 0}
        for user in await self._identity.list_users():
            stats["users"] += 1
            try:
                username = forgejo_username_for(user.email)
                existing = await self.own_account(user.email)
                if existing is None:
                    await self.ensure_user(user.email, user.display_name, user.is_active)
                    stats["created"] += 1
                else:
                    shadow_active = bool(existing.get("active", True)) and not bool(
                        existing.get("prohibit_login", False))
                    if shadow_active != user.is_active:
                        await self.set_user_active(username, user.is_active)
                        stats["suspended" if not user.is_active else "reactivated"] += 1
                stats["pats_pruned"] += await self._prune_expired_pats(username)
            except Exception as e:
                logger.warning("reconcile error for %s: %s", user.email, e)
                stats["errors"] += 1
        return stats
