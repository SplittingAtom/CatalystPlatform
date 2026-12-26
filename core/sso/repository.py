"""All SSO SQL. Every name is schema-qualified (supabase-db search_path is
``auth, public`` and GoTrue owns ``auth.sso_providers``).

``SsoRepository`` combines three focused query mixins:

* this module: providers, mappings, group ceiling look-ups, audit
* ``repository_users``: users, identities, expected links, memberships
* ``repository_sessions``: ``sso_sessions`` and GoTrue session purges
"""

from __future__ import annotations

import logging
from typing import Any, Iterable, Optional

from core.sso.models import Provider
from core.sso.repository_base import _Base
from core.sso.repository_sessions import SessionQueries
from core.sso.repository_users import UserQueries
from models.auth import AuditEventType

logger = logging.getLogger(__name__)

PLATFORM_ADMINISTRATORS_GROUP_ID = "b0000001-0000-0000-0000-000000000001"
ESCALATING_MODULE = "user_management"
ESCALATING_ACCESS = ("contributor", "admin")

_PROVIDER_COLUMNS = (
    "id, slug, display_name, kind, tenant_id, client_id, client_secret_enc, access_claim, "
    "require_mfa, acrs_value, allowed_email_domains, jit_provisioning, max_session_hours, "
    "enabled, managed_by, created_at, updated_at"
)
# Columns an admin PATCH may set (whitelist: the SQL is built from these names only).
UPDATABLE_PROVIDER_COLUMNS = (
    "display_name", "tenant_id", "client_id", "client_secret_enc", "access_claim", "require_mfa",
    "acrs_value", "allowed_email_domains", "jit_provisioning", "max_session_hours", "enabled",
)


class ProviderQueries(_Base):
    # -- providers ---------------------------------------------------------
    def list_providers(self, enabled_only: bool = False) -> list[Provider]:
        where = "WHERE enabled" if enabled_only else ""
        with self._cursor() as cursor:
            cursor.execute(f"SELECT {_PROVIDER_COLUMNS} FROM public.sso_providers {where} "
                           "ORDER BY display_name, slug")
            return [Provider.from_row(r) for r in cursor.fetchall()]

    def get_provider(self, provider_id: str) -> Optional[Provider]:
        with self._cursor() as cursor:
            cursor.execute(f"SELECT {_PROVIDER_COLUMNS} FROM public.sso_providers WHERE id = %s",
                           (provider_id,))
            row = cursor.fetchone()
        return Provider.from_row(row) if row else None

    def get_provider_by_slug(self, slug: str) -> Optional[Provider]:
        with self._cursor() as cursor:
            cursor.execute(f"SELECT {_PROVIDER_COLUMNS} FROM public.sso_providers WHERE slug = %s",
                           (slug,))
            row = cursor.fetchone()
        return Provider.from_row(row) if row else None

    def count_providers(self) -> int:
        with self._cursor() as cursor:
            cursor.execute("SELECT COUNT(*) AS n FROM public.sso_providers")
            return int(cursor.fetchone()["n"])

    def create_provider(self, fields: dict[str, Any], created_by: Optional[str]) -> Provider:
        columns = [c for c in UPDATABLE_PROVIDER_COLUMNS if c in fields] + ["slug", "managed_by"]
        values = [fields[c] for c in columns[:-2]] + [fields["slug"], fields.get("managed_by", "console")]
        columns.append("created_by")
        values.append(created_by)
        placeholders = ", ".join(["%s"] * len(columns))
        with self._cursor() as cursor:
            cursor.execute(
                f"INSERT INTO public.sso_providers ({', '.join(columns)}) VALUES ({placeholders}) "
                f"RETURNING {_PROVIDER_COLUMNS}", values)
            row = cursor.fetchone()
            self._audit(cursor, AuditEventType.SSO_PROVIDER_CHANGED, user_id=created_by,
                        details={"action": "created", "provider_id": str(row["id"])})
        return Provider.from_row(row)

    def update_provider(self, provider_id: str, changes: dict[str, Any],
                        actor_id: Optional[str]) -> Optional[Provider]:
        columns = [c for c in UPDATABLE_PROVIDER_COLUMNS if c in changes]
        with self._cursor() as cursor:
            if columns:
                assignments = ", ".join(f"{c} = %s" for c in columns)
                cursor.execute(
                    f"UPDATE public.sso_providers SET {assignments} WHERE id = %s RETURNING {_PROVIDER_COLUMNS}",
                    [changes[c] for c in columns] + [provider_id])
            else:
                cursor.execute(f"SELECT {_PROVIDER_COLUMNS} FROM public.sso_providers WHERE id = %s",
                               (provider_id,))
            row = cursor.fetchone()
            if row and columns:
                self._audit(cursor, AuditEventType.SSO_PROVIDER_CHANGED, user_id=actor_id,
                            details={"action": "updated", "provider_id": provider_id,
                                     "fields": sorted(c for c in columns if c != "client_secret_enc")
                                     + (["client_secret"] if "client_secret_enc" in columns else [])})
        return Provider.from_row(row) if row else None

    def delete_provider(self, provider_id: str, actor_id: Optional[str]) -> bool:
        with self._cursor() as cursor:
            cursor.execute("DELETE FROM public.sso_providers WHERE id = %s", (provider_id,))
            deleted = cursor.rowcount > 0
            if deleted:
                self._audit(cursor, AuditEventType.SSO_PROVIDER_CHANGED, user_id=actor_id,
                            details={"action": "deleted", "provider_id": provider_id})
        return deleted

    def upsert_secret_provider(self, *, slug: str, display_name: str, tenant_id: str,
                               client_id: str) -> Provider:
        """Secret-managed provider: the secret itself is never stored (NULL)."""
        with self._cursor() as cursor:
            cursor.execute(
                f"""
                INSERT INTO public.sso_providers
                    (slug, display_name, tenant_id, client_id, client_secret_enc, managed_by)
                VALUES (%s, %s, %s, %s, NULL, 'secret')
                ON CONFLICT (slug) DO UPDATE SET
                    display_name = EXCLUDED.display_name, tenant_id = EXCLUDED.tenant_id,
                    client_id = EXCLUDED.client_id, client_secret_enc = NULL, managed_by = 'secret'
                RETURNING {_PROVIDER_COLUMNS}
                """,
                (slug, display_name, tenant_id, client_id),
            )
            return Provider.from_row(cursor.fetchone())

    def count_identities(self, provider_id: str) -> int:
        with self._cursor() as cursor:
            cursor.execute("SELECT COUNT(*) AS n FROM public.sso_identities WHERE provider_id = %s",
                           (provider_id,))
            return int(cursor.fetchone()["n"])

    def identity_counts(self) -> dict[str, int]:
        with self._cursor() as cursor:
            cursor.execute("SELECT provider_id, COUNT(*) AS n FROM public.sso_identities GROUP BY provider_id")
            return {str(r["provider_id"]): int(r["n"]) for r in cursor.fetchall()}

    # -- mappings ------------------------------------------------------------
    def list_mappings(self, provider_id: str) -> list[dict[str, Any]]:
        with self._cursor() as cursor:
            cursor.execute(
                "SELECT m.id, m.provider_id, m.claim_value, m.group_id, g.name AS group_name, "
                "m.created_by, m.created_at FROM public.sso_access_mappings m "
                "JOIN public.groups g ON g.id = m.group_id WHERE m.provider_id = %s "
                "ORDER BY m.claim_value, g.name", (provider_id,))
            return [dict(r) for r in cursor.fetchall()]

    def create_mapping(self, provider_id: str, claim_value: str, group_id: str,
                       actor_id: Optional[str]) -> Optional[dict[str, Any]]:
        """The new mapping, or None when it already exists."""
        with self._cursor() as cursor:
            cursor.execute(
                "INSERT INTO public.sso_access_mappings (provider_id, claim_value, group_id, created_by) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (provider_id, claim_value, group_id) DO NOTHING "
                "RETURNING id, provider_id, claim_value, group_id, created_by, created_at",
                (provider_id, claim_value, group_id, actor_id))
            row = cursor.fetchone()
            if row:
                self._audit(cursor, AuditEventType.SSO_MAPPING_CHANGED, user_id=actor_id,
                            details={"action": "created", "provider_id": provider_id,
                                     "mapping_id": str(row["id"]), "group_id": group_id})
        return dict(row) if row else None

    def delete_mapping(self, provider_id: str, mapping_id: str, actor_id: Optional[str]) -> bool:
        with self._cursor() as cursor:
            cursor.execute("DELETE FROM public.sso_access_mappings WHERE id = %s AND provider_id = %s",
                           (mapping_id, provider_id))
            deleted = cursor.rowcount > 0
            if deleted:
                self._audit(cursor, AuditEventType.SSO_MAPPING_CHANGED, user_id=actor_id,
                            details={"action": "deleted", "provider_id": provider_id,
                                     "mapping_id": mapping_id})
        return deleted

    def mapped_group_ids(self, provider_id: str, values: Iterable[str]) -> set[str]:
        values = list(values)
        if not values:
            return set()
        with self._cursor() as cursor:
            cursor.execute(
                "SELECT DISTINCT group_id FROM public.sso_access_mappings "
                "WHERE provider_id = %s AND claim_value = ANY(%s)", (provider_id, values))
            return {str(r["group_id"]) for r in cursor.fetchall()}

    # -- groups (ceiling) ----------------------------------------------------
    def group_exists(self, group_id: str) -> bool:
        with self._cursor() as cursor:
            cursor.execute("SELECT 1 FROM public.groups WHERE id = %s", (group_id,))
            return cursor.fetchone() is not None

    def escalating_group_ids(self, group_ids: Iterable[str]) -> set[str]:
        """Groups whose role or overrides grant contributor/admin on user_management."""
        group_ids = list(group_ids)
        if not group_ids:
            return set()
        with self._cursor() as cursor:
            cursor.execute(
                """
                SELECT g.id FROM public.groups g
                WHERE g.id = ANY(%s::uuid[]) AND (
                    EXISTS (SELECT 1 FROM public.role_permissions rp
                            WHERE rp.role_id = g.role_id AND rp.module::text = %s AND rp.access::text = ANY(%s))
                    OR EXISTS (SELECT 1 FROM public.group_permissions gp
                               WHERE gp.group_id = g.id AND gp.module::text = %s AND gp.access::text = ANY(%s)))
                """,
                (group_ids, ESCALATING_MODULE, list(ESCALATING_ACCESS),
                 ESCALATING_MODULE, list(ESCALATING_ACCESS)))
            return {str(r["id"]) for r in cursor.fetchall()}

    def group_ids_by_name(self, names: Iterable[str]) -> dict[str, str]:
        names = list(names)
        with self._cursor() as cursor:
            cursor.execute("SELECT id, name FROM public.groups WHERE name = ANY(%s)", (names,))
            return {r["name"]: str(r["id"]) for r in cursor.fetchall()}


class SsoRepository(SessionQueries, UserQueries, ProviderQueries):
    """The one object the SSO code talks to (tests substitute an in-memory fake)."""
