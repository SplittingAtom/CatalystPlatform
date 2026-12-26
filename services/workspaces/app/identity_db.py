"""Read-only access to the Catalyst identity source (public.users).

Catalyst is the single identity source of truth (identity ADR); the BFF
only ever READS it — all writes stay in the main API. Uses asyncpg with a
tiny lazy pool so tests can inject a fake.
"""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class IdentityUser:
    id: str
    email: str
    display_name: str
    is_active: bool
    is_super_admin: bool


class IdentityDB:
    def __init__(self, dsn: str):
        self._dsn = dsn
        self._pool: Any = None

    async def _get_pool(self):
        if self._pool is None:
            import asyncpg
            self._pool = await asyncpg.create_pool(self._dsn, min_size=1, max_size=3)
        return self._pool

    async def list_users(self) -> list[IdentityUser]:
        pool = await self._get_pool()
        rows = await pool.fetch(
            "SELECT id, email, display_name, is_active, is_super_admin FROM public.users"
        )
        return [
            IdentityUser(
                id=str(row["id"]), email=row["email"],
                display_name=row["display_name"] or "",
                is_active=bool(row["is_active"]),
                is_super_admin=bool(row["is_super_admin"]),
            )
            for row in rows
        ]

    async def get_user_by_email(self, email: str) -> IdentityUser | None:
        pool = await self._get_pool()
        row = await pool.fetchrow(
            "SELECT id, email, display_name, is_active, is_super_admin "
            "FROM public.users WHERE lower(email) = lower($1)", email,
        )
        if row is None:
            return None
        return IdentityUser(
            id=str(row["id"]), email=row["email"],
            display_name=row["display_name"] or "",
            is_active=bool(row["is_active"]),
            is_super_admin=bool(row["is_super_admin"]),
        )

    async def session_refusal(self, subject: str, gotrue_session_id: str | None,
                              sso_enabled: bool = True) -> str | None:
        """Why a Foundry session may no longer establish/refresh, or None (spec §9).

        * the Catalyst user is missing or deactivated;
        * the GoTrue session it extends is gone (signed out, deactivated, SSO
          purge / kill switch);
        * it is an SSO session past ``max_session_hours``, of a disabled provider,
          or SSO is switched off (``SSO_ENABLED=false``, kill switch).

        Read-only. Raises on a database error (callers fail closed with 503).
        """
        pool = await self._get_pool()
        active = await pool.fetchval(
            "SELECT is_active FROM public.users WHERE supabase_id::text = $1", subject)
        if not active:
            return "inactive"
        if not gotrue_session_id:
            return None  # sessions established before SSO: user check only
        alive = await pool.fetchval(
            "SELECT EXISTS (SELECT 1 FROM auth.sessions WHERE id::text = $1)", gotrue_session_id)
        if not alive:
            return "session_ended"
        row = await pool.fetchrow(
            "SELECT (s.expires_at IS NOT NULL AND s.expires_at <= NOW()) AS expired, p.enabled "
            "FROM public.sso_sessions s JOIN public.sso_providers p ON p.id = s.provider_id "
            "WHERE s.gotrue_session_id::text = $1", gotrue_session_id)
        if row is None:
            return None  # a password session
        if not sso_enabled:
            return "kill_switch"
        if not row["enabled"]:
            return "provider_disabled"
        return "expired" if row["expired"] else None

    async def aclose(self):
        if self._pool is not None:
            await self._pool.close()
