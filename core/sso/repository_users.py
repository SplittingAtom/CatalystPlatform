"""SSO user, identity, expected-link and membership SQL (schema-qualified)."""

from __future__ import annotations

from typing import Any, Iterable, Optional

from psycopg2 import errors as pg_errors

from core.sso.models import SsoUser
from core.sso.repository_base import _Base
from models.auth import AuditEventType

_USER_COLUMNS = ("id, email, display_name, is_active, is_super_admin, setup_super_admin, "
                 "is_idp_managed, role_id, supabase_id")


def managed_marker(provider_id: str) -> str:
    """``user_groups.added_via`` value for memberships a provider's mapping created."""
    return f"idp:{provider_id}"


class UserQueries(_Base):
    # -- users ------------------------------------------------------------------
    def get_sso_user(self, user_id: str) -> Optional[SsoUser]:
        with self._cursor() as cursor:
            cursor.execute(f"SELECT {_USER_COLUMNS} FROM public.users WHERE id = %s", (user_id,))
            row = cursor.fetchone()
        return SsoUser.from_row(row) if row else None

    def get_sso_user_by_external_id(self, supabase_id: str) -> Optional[SsoUser]:
        with self._cursor() as cursor:
            cursor.execute(f"SELECT {_USER_COLUMNS} FROM public.users WHERE supabase_id = %s",
                           (supabase_id,))
            row = cursor.fetchone()
        return SsoUser.from_row(row) if row else None

    def find_user_by_email(self, email: str) -> Optional[SsoUser]:
        with self._cursor() as cursor:
            cursor.execute(f"SELECT {_USER_COLUMNS} FROM public.users WHERE lower(email) = lower(%s) "
                           "ORDER BY created_at LIMIT 1", (email,))
            row = cursor.fetchone()
        return SsoUser.from_row(row) if row else None

    def is_idp_managed(self, user_id: str) -> bool:
        with self._cursor() as cursor:
            cursor.execute("SELECT is_idp_managed FROM public.users WHERE id = %s", (user_id,))
            row = cursor.fetchone()
        return bool(row and row["is_idp_managed"])

    def has_password(self, supabase_id: Optional[str]) -> bool:
        """Whether the GoTrue identity can sign in with a password (same database)."""
        if not supabase_id:
            return False
        with self._cursor() as cursor:
            cursor.execute(
                "SELECT (encrypted_password IS NOT NULL AND encrypted_password <> '') AS has_pw "
                "FROM auth.users WHERE id = %s", (supabase_id,))
            row = cursor.fetchone()
        return bool(row and row["has_pw"])

    def gotrue_user_by_email(self, email: str) -> Optional[dict[str, Any]]:
        """GoTrue identity for an address (same database): ``{id, has_password, app_user_id}``.

        One indexed query instead of paging GoTrue's admin list (review L7).
        """
        with self._cursor() as cursor:
            cursor.execute(
                "SELECT a.id, (a.encrypted_password IS NOT NULL AND a.encrypted_password <> '') AS has_password, "
                "u.id AS app_user_id FROM auth.users a LEFT JOIN public.users u ON u.supabase_id = a.id "
                "WHERE lower(a.email) = lower(%s) ORDER BY a.created_at LIMIT 1", (email,))
            row = cursor.fetchone()
        if not row:
            return None
        return {"id": str(row["id"]), "has_password": bool(row["has_password"]),
                "app_user_id": str(row["app_user_id"]) if row["app_user_id"] else None}

    def create_jit_user(self, *, email: str, display_name: Optional[str], subject: str) -> str:
        """A new SSO-only user: no direct role, never super admin (first-user rule never runs)."""
        with self._cursor() as cursor:
            cursor.execute(
                "INSERT INTO public.users (email, display_name, role_id, is_super_admin, idp_source, "
                "idp_id, is_idp_managed) VALUES (%s, %s, NULL, FALSE, 'entra', %s, TRUE) RETURNING id",
                (email, display_name or email.split("@")[0], subject))
            user_id = str(cursor.fetchone()["id"])
            self._audit(cursor, AuditEventType.USER_CREATED, user_id=None,
                        details={"created_user_id": user_id, "created_user_email": email,
                                 "method": "sso_jit"})
        return user_id

    def set_supabase_id(self, user_id: str, supabase_id: str) -> None:
        with self._cursor() as cursor:
            cursor.execute("UPDATE public.users SET supabase_id = %s WHERE id = %s",
                           (supabase_id, user_id))

    def touch_sign_in(self, provider_id: str, subject: str, user_id: str) -> None:
        with self._cursor() as cursor:
            cursor.execute("UPDATE public.sso_identities SET last_sign_in_at = NOW() "
                           "WHERE provider_id = %s AND subject = %s", (provider_id, subject))
            cursor.execute("UPDATE public.users SET last_login_at = NOW() WHERE id = %s", (user_id,))

    def user_has_access(self, user_id: str) -> bool:
        """Any group membership, a direct role, or super admin."""
        with self._cursor() as cursor:
            cursor.execute(
                "SELECT (u.is_super_admin OR u.role_id IS NOT NULL OR EXISTS "
                "(SELECT 1 FROM public.user_groups ug WHERE ug.user_id = u.id)) AS ok "
                "FROM public.users u WHERE u.id = %s", (user_id,))
            row = cursor.fetchone()
        return bool(row and row["ok"])

    # -- identities -------------------------------------------------------------
    def find_identity_user_id(self, provider_id: str, subject: str) -> Optional[str]:
        with self._cursor() as cursor:
            cursor.execute("SELECT user_id FROM public.sso_identities WHERE provider_id = %s AND subject = %s",
                           (provider_id, subject))
            row = cursor.fetchone()
        return str(row["user_id"]) if row else None

    def create_identity(self, *, provider_id: str, subject: str, tenant_id: str, user_id: str,
                        linked_via: str, email: Optional[str], actor_id: Optional[str] = None) -> bool:
        """False when either key is already linked (unique violation): nothing changes."""
        try:
            with self._cursor() as cursor:
                cursor.execute(
                    "INSERT INTO public.sso_identities (provider_id, subject, tenant_id, user_id, linked_via, "
                    "email_at_link) VALUES (%s, %s, %s, %s, %s, %s)",
                    (provider_id, subject, tenant_id, user_id, linked_via, email))
                cursor.execute("UPDATE public.users SET idp_id = %s, idp_source = 'entra' WHERE id = %s",
                               (subject, user_id))
                self._audit(cursor, AuditEventType.SSO_LINK_CHANGED, user_id=actor_id or user_id,
                            details={"action": "created", "method": linked_via,
                                     "provider_id": provider_id, "target_user_id": user_id})
        except pg_errors.UniqueViolation:
            return False
        return True

    def list_identities(self, user_id: str) -> list[dict[str, Any]]:
        with self._cursor() as cursor:
            cursor.execute(
                "SELECT i.provider_id, p.display_name AS provider_name, i.linked_via, i.linked_at, "
                "i.last_sign_in_at FROM public.sso_identities i JOIN public.sso_providers p "
                "ON p.id = i.provider_id WHERE i.user_id = %s ORDER BY i.linked_at", (user_id,))
            return [dict(r) for r in cursor.fetchall()]

    def delete_identity(self, user_id: str, provider_id: str, actor_id: Optional[str]) -> bool:
        with self._cursor() as cursor:
            cursor.execute("DELETE FROM public.sso_identities WHERE user_id = %s AND provider_id = %s",
                           (user_id, provider_id))
            deleted = cursor.rowcount > 0
            if deleted:
                self._audit(cursor, AuditEventType.SSO_LINK_CHANGED, user_id=actor_id,
                            details={"action": "removed", "provider_id": provider_id,
                                     "target_user_id": user_id})
        return deleted

    # -- expected links -----------------------------------------------------------
    def consume_expected_link(self, provider_id: str, user_id: str) -> bool:
        """Single use: marks an open, unexpired expectation consumed."""
        with self._cursor() as cursor:
            cursor.execute(
                "UPDATE public.sso_expected_links SET consumed_at = NOW() WHERE provider_id = %s "
                "AND user_id = %s AND consumed_at IS NULL AND expires_at > NOW() RETURNING id",
                (provider_id, user_id))
            return cursor.fetchone() is not None

    def open_expected_links(self, user_id: str) -> list[dict[str, Any]]:
        with self._cursor() as cursor:
            cursor.execute(
                "SELECT provider_id, expires_at FROM public.sso_expected_links WHERE user_id = %s "
                "AND consumed_at IS NULL AND expires_at > NOW() ORDER BY created_at", (user_id,))
            return [dict(r) for r in cursor.fetchall()]

    def create_expected_link(self, provider_id: str, user_id: str, actor_id: Optional[str]) -> dict[str, Any]:
        with self._cursor() as cursor:
            cursor.execute(
                "DELETE FROM public.sso_expected_links WHERE provider_id = %s AND user_id = %s "
                "AND consumed_at IS NULL", (provider_id, user_id))
            cursor.execute(
                "INSERT INTO public.sso_expected_links (provider_id, user_id, created_by) "
                "VALUES (%s, %s, %s) RETURNING provider_id, expires_at", (provider_id, user_id, actor_id))
            row = dict(cursor.fetchone())
            self._audit(cursor, AuditEventType.SSO_LINK_CHANGED, user_id=actor_id,
                        details={"action": "expected", "provider_id": provider_id, "target_user_id": user_id})
        return row

    def delete_expected_link(self, provider_id: str, user_id: str, actor_id: Optional[str]) -> bool:
        with self._cursor() as cursor:
            cursor.execute("DELETE FROM public.sso_expected_links WHERE provider_id = %s AND user_id = %s "
                           "AND consumed_at IS NULL", (provider_id, user_id))
            deleted = cursor.rowcount > 0
            if deleted:
                self._audit(cursor, AuditEventType.SSO_LINK_CHANGED, user_id=actor_id,
                            details={"action": "expectation_withdrawn", "provider_id": provider_id,
                                     "target_user_id": user_id})
        return deleted

    # -- memberships ----------------------------------------------------------------
    def managed_group_ids(self, user_id: str, provider_id: str) -> set[str]:
        with self._cursor() as cursor:
            cursor.execute("SELECT group_id FROM public.user_groups WHERE user_id = %s AND added_via = %s",
                           (user_id, managed_marker(provider_id)))
            return {str(r["group_id"]) for r in cursor.fetchall()}

    def add_managed_memberships(self, user_id: str, provider_id: str, group_ids: Iterable[str]) -> set[str]:
        """Inserted group ids. An existing (manual) row stays as it is."""
        added: set[str] = set()
        with self._cursor() as cursor:
            for group_id in sorted(group_ids):
                cursor.execute(
                    "INSERT INTO public.user_groups (user_id, group_id, added_via) VALUES (%s, %s, %s) "
                    "ON CONFLICT (user_id, group_id) DO NOTHING RETURNING group_id",
                    (user_id, group_id, managed_marker(provider_id)))
                if cursor.fetchone() is not None:
                    added.add(group_id)
        return added

    def remove_managed_memberships(self, user_id: str, provider_id: str, group_ids: Iterable[str]) -> set[str]:
        """Deleted group ids; only rows this provider manages (manual rows never)."""
        group_ids = list(group_ids)
        if not group_ids:
            return set()
        with self._cursor() as cursor:
            cursor.execute(
                "DELETE FROM public.user_groups WHERE user_id = %s AND added_via = %s "
                "AND group_id = ANY(%s::uuid[]) RETURNING group_id",
                (user_id, managed_marker(provider_id), group_ids))
            return {str(r["group_id"]) for r in cursor.fetchall()}

    def membership_added_via(self, user_id: str, group_id: str) -> Optional[str]:
        with self._cursor() as cursor:
            cursor.execute("SELECT added_via FROM public.user_groups WHERE user_id = %s AND group_id = %s",
                           (user_id, group_id))
            row = cursor.fetchone()
        return row["added_via"] if row else None

    def take_over_membership(self, user_id: str, group_id: str, actor_id: Optional[str]) -> bool:
        with self._cursor() as cursor:
            cursor.execute(
                "UPDATE public.user_groups SET added_via = NULL WHERE user_id = %s AND group_id = %s "
                "AND added_via IS NOT NULL RETURNING added_via", (user_id, group_id))
            changed = cursor.fetchone() is not None
            if changed:
                self._audit(cursor, AuditEventType.SSO_MEMBERSHIP_CHANGED, user_id=actor_id,
                            details={"action": "taken_over", "target_user_id": user_id,
                                     "group_id": group_id})
        return changed
