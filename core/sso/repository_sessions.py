"""``sso_sessions`` rows and GoTrue session purges (same database, ``auth.*``)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from core.sso.models import SessionRow
from core.sso.repository_base import _Base
from models.auth import AuditEventType

# The scopes a purge may target -> the WHERE clause over public.sso_sessions.
_PURGE_SCOPES = {
    "all": ("TRUE", ()),
    "provider": ("provider_id = %s", ("provider_id",)),
    "user": ("user_id = %s", ("user_id",)),
    "user_provider": ("user_id = %s AND provider_id = %s", ("user_id", "provider_id")),
    "session": ("gotrue_session_id = %s", ("session_id",)),
}


class SessionQueries(_Base):
    def insert_session(self, *, session_id: str, provider_id: str, user_id: str, mfa_satisfied: bool,
                       acrs: list[str], amr: list[str], auth_time: Optional[datetime],
                       expires_at: Optional[datetime]) -> None:
        with self._cursor() as cursor:
            cursor.execute(
                "INSERT INTO public.sso_sessions (gotrue_session_id, provider_id, user_id, mfa_satisfied, "
                "acrs, amr, auth_time, expires_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (gotrue_session_id) DO NOTHING",
                (session_id, provider_id, user_id, mfa_satisfied, acrs, amr, auth_time, expires_at))

    def get_session(self, session_id: str) -> Optional[SessionRow]:
        with self._cursor() as cursor:
            cursor.execute(
                "SELECT s.gotrue_session_id, s.provider_id, s.user_id, s.expires_at, p.enabled "
                "FROM public.sso_sessions s JOIN public.sso_providers p ON p.id = s.provider_id "
                "WHERE s.gotrue_session_id = %s", (session_id,))
            row = cursor.fetchone()
        if not row:
            return None
        return SessionRow(gotrue_session_id=str(row["gotrue_session_id"]), provider_id=str(row["provider_id"]),
                          user_id=str(row["user_id"]), expires_at=row["expires_at"],
                          provider_enabled=bool(row["enabled"]))

    def purge_sessions(self, scope: str, *, provider_id: Optional[str] = None, user_id: Optional[str] = None,
                       session_id: Optional[str] = None, reason: str = "revoked",
                       actor_id: Optional[str] = None) -> int:
        """Delete GoTrue sessions (refresh tokens cascade) for matching SSO rows, then the rows."""
        where, names = _PURGE_SCOPES[scope]
        values: dict[str, Any] = {"provider_id": provider_id, "user_id": user_id, "session_id": session_id}
        params = tuple(values[n] for n in names)
        with self._cursor() as cursor:
            cursor.execute(
                f"DELETE FROM auth.refresh_tokens WHERE session_id IN "
                f"(SELECT gotrue_session_id FROM public.sso_sessions WHERE {where})", params)
            cursor.execute(
                f"DELETE FROM auth.sessions WHERE id IN "
                f"(SELECT gotrue_session_id FROM public.sso_sessions WHERE {where})", params)
            cursor.execute(f"DELETE FROM public.sso_sessions WHERE {where}", params)
            count = cursor.rowcount
            if count > 0:
                self._audit(cursor, AuditEventType.SSO_SESSION_REVOKED, user_id=actor_id,
                            details={"reason": reason, "scope": scope, "count": count,
                                     **({"provider_id": provider_id} if provider_id else {}),
                                     **({"target_user_id": user_id} if user_id else {})})
        return count

    def purge_user_gotrue_sessions(self, user_id: str, actor_id: Optional[str] = None) -> int:
        """Every GoTrue session of the user, SSO or not, and their SSO rows."""
        with self._cursor() as cursor:
            return revoke_user_sessions_in_tx(cursor, user_id, actor_id)


def revoke_user_sessions_in_tx(cursor: Any, user_id: str, actor_id: Optional[str]) -> int:
    """Deactivation: delete the user's GoTrue sessions + refresh tokens and SSO rows
    on the CALLER's transaction, so deactivation and revocation commit or fail
    together (no "deactivated" with live refresh tokens). Raises on error."""
    cursor.execute("SELECT supabase_id FROM public.users WHERE id = %s", (str(user_id),))
    row = cursor.fetchone()
    supabase_id = str(row["supabase_id"]) if row and row.get("supabase_id") else None
    count = 0
    if supabase_id:
        cursor.execute("DELETE FROM auth.refresh_tokens WHERE user_id = %s", (supabase_id,))
        cursor.execute("DELETE FROM auth.sessions WHERE user_id = %s", (supabase_id,))
        count = max(cursor.rowcount, 0)
    cursor.execute("DELETE FROM public.sso_sessions WHERE user_id = %s", (str(user_id),))
    _Base._audit(cursor, AuditEventType.SSO_SESSION_REVOKED, user_id=str(actor_id) if actor_id else None,
                 details={"reason": "deactivated", "scope": "user", "count": count,
                          "target_user_id": str(user_id)})
    return count
