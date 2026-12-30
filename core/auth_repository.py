"""Authentication repository for database-backed user, role, and group management."""

import json
import logging
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator, Optional
from uuid import UUID

from psycopg2.extras import RealDictCursor

from core.api_keys import generate_api_key, verify_api_key
from core.auth_events import after_commit, record_audit_event
from core.base_repository import BaseRepository
from core.permissions import calculate_effective_permissions
from core.oauth.hooks import REASON_DEACTIVATED
from core.oauth.repository_grants import revoke_user_grants_in_tx
from core.sso.repository_sessions import revoke_user_sessions_in_tx
from models.auth import (
    AccessLevel,
    AuditEventType,
    AuthAuditLogItem,
    CurrentUser,
    Group,
    GroupCreate,
    GroupSummary,
    GroupUpdate,
    Module,
    Permission,
    Role,
    RoleCreate,
    RoleUpdate,
    ServiceAccount,
    ServiceAccountCreate,
    ServiceAccountWithKey,
    User,
    UserCreate,
    UserSummary,
    UserUpdate,
)

logger = logging.getLogger(__name__)


class AuthRepository(BaseRepository):
    """Repository for authentication CRUD operations."""

    @contextmanager
    def _get_cursor(self) -> Iterator[RealDictCursor]:
        """A transaction cursor whose identity events publish after it commits (CAT-198)."""
        with after_commit(), super()._get_cursor() as cursor:
            yield cursor

    def _log_audit(
        self,
        cursor: RealDictCursor,
        event_type: AuditEventType,
        user_id: Optional[UUID] = None,
        service_account_id: Optional[UUID] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        details: Optional[dict] = None,
    ) -> None:
        """Log an authentication audit event."""
        cursor.execute(
            """
            INSERT INTO public.auth_audit_log (event_type, user_id, service_account_id, ip_address, user_agent, details)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                event_type.value,
                str(user_id) if user_id else None,
                str(service_account_id) if service_account_id else None,
                ip_address,
                user_agent,
                json.dumps(details) if details else None,
            ),
        )
        # Identity event for this write; published after the transaction commits.
        record_audit_event(event_type, actor_id=user_id,
                           service_account_id=service_account_id, details=details)

    def _row_to_permission(self, row: dict) -> Optional[Permission]:
        """Convert a database row to a Permission model.

        Returns None for rows with a malformed module key or access level.
        Well-formed grants for unregistered modules are kept — they stay
        inert (see core.permissions.has_access) until the module is
        registered.
        """
        try:
            return Permission(
                module=row["module"],
                access=AccessLevel(row["access"]),
            )
        except ValueError:
            logger.warning(
                "Skipping permission row with invalid module key or access level: %s",
                row["module"],
            )
            return None

    def _get_role_permissions(self, cursor: RealDictCursor, role_id: UUID) -> list[Permission]:
        """Get permissions for a role."""
        cursor.execute(
            "SELECT module, access FROM public.role_permissions WHERE role_id = %s",
            (str(role_id),),
        )
        permissions = [self._row_to_permission(row) for row in cursor.fetchall()]
        return [p for p in permissions if p is not None]

    def _get_group_permissions(self, cursor: RealDictCursor, group_id: UUID) -> list[Permission]:
        """Get permissions for a group."""
        cursor.execute(
            "SELECT module, access FROM public.group_permissions WHERE group_id = %s",
            (str(group_id),),
        )
        permissions = [self._row_to_permission(row) for row in cursor.fetchall()]
        return [p for p in permissions if p is not None]

    # =========================================================================
    # Role CRUD
    # =========================================================================

    def get_role(self, role_id: UUID) -> Optional[Role]:
        """Get a role by ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, name, description, is_default, created_at, updated_at
                FROM public.roles WHERE id = %s
                """,
                (str(role_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None

            permissions = self._get_role_permissions(cursor, role_id)
            return Role(
                id=row["id"],
                name=row["name"],
                description=row["description"],
                is_default=row["is_default"],
                permissions=permissions,
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def get_all_roles(self) -> list[Role]:
        """Get all roles."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, name, description, is_default, created_at, updated_at
                FROM public.roles ORDER BY name
                """
            )
            roles = []
            for row in cursor.fetchall():
                permissions = self._get_role_permissions(cursor, row["id"])
                roles.append(Role(
                    id=row["id"],
                    name=row["name"],
                    description=row["description"],
                    is_default=row["is_default"],
                    permissions=permissions,
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                ))
            return roles

    def get_default_role(self) -> Optional[Role]:
        """Get the default role for new users."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, name, description, is_default, created_at, updated_at
                FROM public.roles WHERE is_default = TRUE LIMIT 1
                """
            )
            row = cursor.fetchone()
            if not row:
                return None

            permissions = self._get_role_permissions(cursor, row["id"])
            return Role(
                id=row["id"],
                name=row["name"],
                description=row["description"],
                is_default=row["is_default"],
                permissions=permissions,
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def create_role(self, role: RoleCreate, actor_id: Optional[UUID] = None) -> Role:
        """Create a new role."""
        with self._get_cursor() as cursor:
            # If this is a default role, unset other defaults
            if role.is_default:
                cursor.execute("UPDATE public.roles SET is_default = FALSE WHERE is_default = TRUE")

            cursor.execute(
                """
                INSERT INTO public.roles (name, description, is_default)
                VALUES (%s, %s, %s)
                RETURNING id, name, description, is_default, created_at, updated_at
                """,
                (role.name, role.description, role.is_default),
            )
            row = cursor.fetchone()

            # Insert permissions
            for perm in role.permissions:
                cursor.execute(
                    """
                    INSERT INTO public.role_permissions (role_id, module, access)
                    VALUES (%s, %s, %s)
                    """,
                    (str(row["id"]), perm.module, perm.access.value),
                )

            self._log_audit(
                cursor,
                AuditEventType.ROLE_CREATED,
                user_id=actor_id,
                details={"role_name": role.name},
            )

            return Role(
                id=row["id"],
                name=row["name"],
                description=row["description"],
                is_default=row["is_default"],
                permissions=role.permissions,
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def update_role(
        self,
        role_id: UUID,
        update: RoleUpdate,
        actor_id: Optional[UUID] = None,
    ) -> Optional[Role]:
        """Update a role."""
        with self._get_cursor() as cursor:
            # Build update query
            updates = []
            params = []

            if update.name is not None:
                updates.append("name = %s")
                params.append(update.name)
            if update.description is not None:
                updates.append("description = %s")
                params.append(update.description)
            if update.is_default is not None:
                if update.is_default:
                    cursor.execute("UPDATE public.roles SET is_default = FALSE WHERE is_default = TRUE")
                updates.append("is_default = %s")
                params.append(update.is_default)

            if updates:
                params.append(str(role_id))
                cursor.execute(
                    f"UPDATE public.roles SET {', '.join(updates)} WHERE id = %s",
                    params,
                )

            # Update permissions if provided
            if update.permissions is not None:
                cursor.execute(
                    "DELETE FROM public.role_permissions WHERE role_id = %s",
                    (str(role_id),),
                )
                for perm in update.permissions:
                    cursor.execute(
                        """
                        INSERT INTO public.role_permissions (role_id, module, access)
                        VALUES (%s, %s, %s)
                        """,
                        (str(role_id), perm.module, perm.access.value),
                    )

            self._log_audit(
                cursor,
                AuditEventType.ROLE_UPDATED,
                user_id=actor_id,
                details={"role_id": str(role_id),
                         "permissions_changed": update.permissions is not None},
            )

        return self.get_role(role_id)

    def delete_role(self, role_id: UUID, actor_id: Optional[UUID] = None) -> bool:
        """Delete a role."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT name FROM public.roles WHERE id = %s",
                (str(role_id),),
            )
            row = cursor.fetchone()
            if not row:
                return False

            cursor.execute("DELETE FROM public.roles WHERE id = %s", (str(role_id),))

            self._log_audit(
                cursor,
                AuditEventType.ROLE_DELETED,
                user_id=actor_id,
                details={"role_id": str(role_id), "role_name": row["name"]},
            )

            return True

    # =========================================================================
    # User CRUD
    # =========================================================================

    def get_user(self, user_id: UUID) -> Optional[User]:
        """Get a user by ID with full details."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT u.id, u.supabase_id, u.email, u.display_name, u.role_id,
                       u.is_active, u.is_super_admin, u.last_login_at, u.created_at, u.updated_at,
                       u.is_idp_managed, u.setup_super_admin,
                       r.name as role_name
                FROM public.users u
                LEFT JOIN public.roles r ON r.id = u.role_id
                WHERE u.id = %s
                """,
                (str(user_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None

            return self._build_user(cursor, row)

    def get_user_by_supabase_id(self, supabase_id: UUID) -> Optional[User]:
        """Get a user by their Supabase ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT u.id, u.supabase_id, u.email, u.display_name, u.role_id,
                       u.is_active, u.is_super_admin, u.last_login_at, u.created_at, u.updated_at,
                       u.is_idp_managed, u.setup_super_admin,
                       r.name as role_name
                FROM public.users u
                LEFT JOIN public.roles r ON r.id = u.role_id
                WHERE u.supabase_id = %s
                """,
                (str(supabase_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None

            return self._build_user(cursor, row)

    def get_user_by_email(self, email: str) -> Optional[User]:
        """Get a user by email."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT u.id, u.supabase_id, u.email, u.display_name, u.role_id,
                       u.is_active, u.is_super_admin, u.last_login_at, u.created_at, u.updated_at,
                       u.is_idp_managed, u.setup_super_admin,
                       r.name as role_name
                FROM public.users u
                LEFT JOIN public.roles r ON r.id = u.role_id
                WHERE u.email = %s
                """,
                (email,),
            )
            row = cursor.fetchone()
            if not row:
                return None

            return self._build_user(cursor, row)

    def _get_role_with_cursor(self, cursor: RealDictCursor, role_id: UUID) -> Optional[Role]:
        """Get a role by ID using an existing cursor (avoids opening new connection)."""
        cursor.execute(
            """
            SELECT id, name, description, is_default, created_at, updated_at
            FROM public.roles WHERE id = %s
            """,
            (str(role_id),),
        )
        role_row = cursor.fetchone()
        if not role_row:
            return None

        permissions = self._get_role_permissions(cursor, role_id)
        return Role(
            id=role_row["id"],
            name=role_row["name"],
            description=role_row["description"],
            is_default=role_row["is_default"],
            permissions=permissions,
            created_at=role_row["created_at"],
            updated_at=role_row["updated_at"],
        )

    def _build_user(self, cursor: RealDictCursor, row: dict) -> User:
        """Build a User model from a database row.

        Uses batch queries to avoid N+1 query patterns. All role and permission
        data is fetched using the existing cursor rather than opening new connections.
        """
        # Get groups with their roles in a single query
        cursor.execute(
            """
            SELECT g.id, g.name, g.description, g.role_id, g.created_at,
                   r.name as role_name, ug.added_via, sp.display_name AS managed_by_provider
            FROM public.groups g
            JOIN public.user_groups ug ON ug.group_id = g.id
            LEFT JOIN public.roles r ON r.id = g.role_id
            LEFT JOIN public.sso_providers sp ON ug.added_via = 'idp:' || sp.id::text
            WHERE ug.user_id = %s
            """,
            (str(row["id"]),),
        )
        group_rows = cursor.fetchall()

        # Collect all unique role IDs (user's direct role + group roles) for batch fetch
        all_role_ids: set = {g["role_id"] for g in group_rows if g["role_id"]}
        if row["role_id"]:
            all_role_ids.add(row["role_id"])

        # Batch-fetch all roles (user's direct + group roles) and permissions
        roles_by_id: dict[str, Role] = {}
        if all_role_ids:
            placeholders = ",".join(["%s"] * len(all_role_ids))
            role_id_strs = [str(rid) for rid in all_role_ids]

            cursor.execute(
                f"""
                SELECT id, name, description, is_default, created_at, updated_at
                FROM public.roles WHERE id IN ({placeholders})
                """,
                role_id_strs,
            )
            role_rows_map = {str(r["id"]): r for r in cursor.fetchall()}

            # Batch-fetch permissions for all group roles
            cursor.execute(
                f"""
                SELECT role_id, module, access
                FROM public.role_permissions WHERE role_id IN ({placeholders})
                """,
                role_id_strs,
            )
            perms_by_role: dict[str, list[Permission]] = {}
            for perm_row in cursor.fetchall():
                rid = str(perm_row["role_id"])
                if rid not in perms_by_role:
                    perms_by_role[rid] = []
                perms_by_role[rid].append(self._row_to_permission(perm_row))

            for rid_str, role_row in role_rows_map.items():
                roles_by_id[rid_str] = Role(
                    id=role_row["id"],
                    name=role_row["name"],
                    description=role_row["description"],
                    is_default=role_row["is_default"],
                    permissions=perms_by_role.get(rid_str, []),
                    created_at=role_row["created_at"],
                    updated_at=role_row["updated_at"],
                )

        # Batch-fetch all group override permissions in a single query
        group_ids = [g["id"] for g in group_rows]
        overrides_by_group: dict[str, list[Permission]] = {str(gid): [] for gid in group_ids}
        if group_ids:
            placeholders = ",".join(["%s"] * len(group_ids))
            cursor.execute(
                f"""
                SELECT group_id, module, access
                FROM public.group_permissions WHERE group_id IN ({placeholders})
                """,
                [str(gid) for gid in group_ids],
            )
            for perm_row in cursor.fetchall():
                gid = str(perm_row["group_id"])
                if gid in overrides_by_group:
                    overrides_by_group[gid].append(self._row_to_permission(perm_row))

        # Extract user's direct role from the batch result
        role = None
        user_role_permissions: list[Permission] = []
        if row["role_id"]:
            role = roles_by_id.get(str(row["role_id"]))
            if role:
                user_role_permissions = role.permissions

        # Build group summaries and collect roles/permissions
        groups: list[GroupSummary] = []
        group_roles: list[Optional[Role]] = []
        group_override_permissions: list[list[Permission]] = []

        for g in group_rows:
            groups.append(GroupSummary(
                id=g["id"],
                name=g["name"],
                description=g["description"],
                role_id=g["role_id"],
                role_name=g["role_name"],
                added_via=g.get("added_via"),
                managed_by_provider=g.get("managed_by_provider"),
                created_at=g["created_at"],
            ))

            if g["role_id"]:
                group_roles.append(roles_by_id.get(str(g["role_id"])))
            else:
                group_roles.append(None)

            group_override_permissions.append(overrides_by_group.get(str(g["id"]), []))

        # Calculate effective permissions with GBAC model
        effective_permissions = calculate_effective_permissions(
            user_role_permissions=user_role_permissions,
            group_roles=group_roles,
            group_override_permissions=group_override_permissions,
            is_super_admin=row["is_super_admin"],
        )

        return User(
            id=row["id"],
            supabase_id=row["supabase_id"],
            email=row["email"],
            display_name=row["display_name"],
            role_id=row["role_id"],
            role=role,
            is_active=row["is_active"],
            is_super_admin=row["is_super_admin"],
            last_login_at=row["last_login_at"],
            is_idp_managed=bool(row.get("is_idp_managed")),
            setup_super_admin=bool(row.get("setup_super_admin")),
            groups=groups,
            effective_permissions=effective_permissions,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def get_all_users(
        self,
        limit: int = 100,
        offset: int = 0,
        include_inactive: bool = False,
    ) -> tuple[list[UserSummary], int]:
        """Get all users with pagination."""
        with self._get_cursor() as cursor:
            where_clause = "" if include_inactive else "WHERE u.is_active = TRUE"

            cursor.execute(f"SELECT COUNT(*) FROM public.users u {where_clause}")
            total = cursor.fetchone()["count"]

            cursor.execute(
                f"""
                SELECT u.id, u.email, u.display_name, u.is_active, u.is_super_admin,
                       u.is_idp_managed, u.setup_super_admin,
                       u.created_at, r.name as role_name,
                       COALESCE(
                         (SELECT array_agg(g.name ORDER BY g.name)
                          FROM public.groups g
                          JOIN public.user_groups ug ON ug.group_id = g.id
                          WHERE ug.user_id = u.id),
                         ARRAY[]::text[]
                       ) as group_names,
                       COALESCE(
                         (SELECT array_agg(p.display_name ORDER BY p.display_name)
                          FROM public.sso_identities si
                          JOIN public.sso_providers p ON p.id = si.provider_id
                          WHERE si.user_id = u.id),
                         ARRAY[]::text[]
                       ) as sso_providers,
                       COALESCE(
                         (SELECT array_agg(p.display_name ORDER BY p.display_name)
                          FROM public.sso_expected_links el
                          JOIN public.sso_providers p ON p.id = el.provider_id
                          WHERE el.user_id = u.id AND el.consumed_at IS NULL
                            AND el.expires_at > NOW()),
                         ARRAY[]::text[]
                       ) as sso_link_pending
                FROM public.users u
                LEFT JOIN public.roles r ON r.id = u.role_id
                {where_clause}
                ORDER BY u.email
                LIMIT %s OFFSET %s
                """,
                (limit, offset),
            )

            users = [
                UserSummary(
                    id=row["id"],
                    email=row["email"],
                    display_name=row["display_name"],
                    is_active=row["is_active"],
                    is_super_admin=row["is_super_admin"],
                    role_name=row["role_name"],
                    group_names=row["group_names"] or [],
                    is_idp_managed=bool(row.get("is_idp_managed")),
                    setup_super_admin=bool(row.get("setup_super_admin")),
                    sso_providers=row.get("sso_providers") or [],
                    sso_link_pending=row.get("sso_link_pending") or [],
                    created_at=row["created_at"],
                )
                for row in cursor.fetchall()
            ]

            return users, total

    def create_user(
        self,
        user: UserCreate,
        supabase_id: Optional[UUID] = None,
        actor_id: Optional[UUID] = None,
    ) -> User:
        """Create a new user."""
        with self._get_cursor() as cursor:
            # Use default role if not specified
            role_id = user.role_id
            if role_id is None:
                default_role = self.get_default_role()
                if default_role:
                    role_id = default_role.id

            cursor.execute(
                """
                INSERT INTO public.users (supabase_id, email, display_name, role_id, is_super_admin)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    str(supabase_id) if supabase_id else None,
                    user.email,
                    user.display_name,
                    str(role_id) if role_id else None,
                    user.is_super_admin,
                ),
            )
            user_id = cursor.fetchone()["id"]

            # Add to groups
            for group_id in user.group_ids:
                cursor.execute(
                    "INSERT INTO public.user_groups (user_id, group_id) VALUES (%s, %s)",
                    (str(user_id), str(group_id)),
                )

            self._log_audit(
                cursor,
                AuditEventType.USER_CREATED,
                user_id=actor_id,
                details={"created_user_id": str(user_id), "created_user_email": user.email},
            )

        return self.get_user(user_id)  # type: ignore

    def update_user(
        self,
        user_id: UUID,
        update: UserUpdate,
        actor_id: Optional[UUID] = None,
    ) -> Optional[User]:
        """Update a user."""
        with self._get_cursor() as cursor:
            before = self._user_audit_snapshot(cursor, user_id)
            updates = []
            params = []

            if update.email is not None:
                updates.append("email = %s")
                params.append(update.email)
            if update.display_name is not None:
                updates.append("display_name = %s")
                params.append(update.display_name)
            if update.role_id is not None:
                updates.append("role_id = %s")
                params.append(str(update.role_id))
            if update.is_active is not None:
                updates.append("is_active = %s")
                params.append(update.is_active)
            if update.is_super_admin is not None:
                updates.append("is_super_admin = %s")
                params.append(update.is_super_admin)

            if updates:
                params.append(str(user_id))
                cursor.execute(
                    f"UPDATE public.users SET {', '.join(updates)} WHERE id = %s",
                    params,
                )
            if update.is_active is False and before.get("is_active"):
                # Same transaction: deactivated <=> sessions revoked (spec §9).
                revoke_user_sessions_in_tx(cursor, user_id, actor_id)
                # ...and <=> MCP connections ended (MCP sign-in spec 4.5).
                revoke_user_grants_in_tx(cursor, str(user_id), reason=REASON_DEACTIVATED,
                                         now=datetime.now(timezone.utc), actor_id=actor_id)

            # Update group memberships
            if update.group_ids is not None:
                # Diff, not delete-all + re-insert: kept rows keep their added_via
                # (an SSO-managed membership must not silently turn manual, C7).
                keep = [str(g) for g in update.group_ids]
                cursor.execute(
                    "DELETE FROM public.user_groups WHERE user_id = %s AND NOT (group_id = ANY(%s::uuid[]))",
                    (str(user_id), keep),
                )
                for group_id in keep:
                    cursor.execute(
                        "INSERT INTO public.user_groups (user_id, group_id) VALUES (%s, %s) "
                        "ON CONFLICT (user_id, group_id) DO NOTHING",
                        (str(user_id), group_id),
                    )

            self._log_audit(
                cursor,
                AuditEventType.USER_UPDATED,
                user_id=actor_id,
                details={"updated_user_id": str(user_id),
                         "changes": self._user_audit_changes(before, update)},
            )

        return self.get_user(user_id)

    @staticmethod
    def _user_audit_snapshot(cursor: RealDictCursor, user_id: UUID) -> dict[str, Any]:
        """The permission-relevant state of a user, for audit change records."""
        cursor.execute(
            # FOR UPDATE: concurrent updates must not both see the same "before"
            # (a stale snapshot would drop or invert deactivation/permission events).
            "SELECT is_active, role_id, is_super_admin FROM public.users WHERE id = %s FOR UPDATE",
            (str(user_id),),
        )
        row = cursor.fetchone() or {}
        cursor.execute(
            "SELECT group_id FROM public.user_groups WHERE user_id = %s", (str(user_id),),
        )
        groups = sorted(str(r["group_id"]) for r in (cursor.fetchall() or []))
        return {
            "is_active": row.get("is_active"),
            "role_id": str(row["role_id"]) if row.get("role_id") else None,
            "is_super_admin": row.get("is_super_admin"),
            "group_ids": groups,
        }

    @staticmethod
    def _user_audit_changes(before: dict[str, Any], update: UserUpdate) -> dict[str, Any]:
        """What a user update sets, for the audit row.

        State and permission fields record ``{"from", "to"}`` (ids as strings);
        profile fields record only ``{"changed": True}`` so their values stay
        out of the audit log and events.
        """
        requested = {
            "role_id": str(update.role_id) if update.role_id is not None else None,
            "is_active": update.is_active,
            "is_super_admin": update.is_super_admin,
            "group_ids": sorted(str(g) for g in update.group_ids) if update.group_ids is not None else None,
        }
        changes: dict[str, Any] = {
            name: {"from": before.get(name), "to": value}
            for name, value in requested.items()
            if value is not None
        }
        for name in ("email", "display_name"):
            if getattr(update, name) is not None:
                changes[name] = {"changed": True}
        return changes

    def delete_user(
        self,
        user_id: UUID,
        actor_id: Optional[UUID] = None,
        hard: bool = False,
    ) -> bool:
        """Deactivate or fully remove a user.

        When ``hard`` is True the ``public.users`` row is physically removed.
        Cascading FK rules on related tables take care of dependent rows
        (``user_groups``, ``sessions``, ``identities``, ``gist_stars``...).
        When ``hard`` is False the row is marked inactive (soft delete).
        """
        with self._get_cursor() as cursor:
            if hard:
                cursor.execute(
                    "DELETE FROM public.users WHERE id = %s",
                    (str(user_id),),
                )
            else:
                cursor.execute(
                    "UPDATE public.users SET is_active = FALSE WHERE id = %s",
                    (str(user_id),),
                )
            # Read before the audit INSERT, which resets rowcount to 1.
            affected = cursor.rowcount > 0
            if not affected:
                return False
            if not hard:
                # Same transaction: deactivated <=> sessions revoked (spec §9).
                revoke_user_sessions_in_tx(cursor, user_id, actor_id)
                # ...and <=> MCP connections ended. A hard delete removes the
                # grants with the person (foreign key, ON DELETE CASCADE).
                revoke_user_grants_in_tx(cursor, str(user_id), reason=REASON_DEACTIVATED,
                                         now=datetime.now(timezone.utc), actor_id=actor_id)

            self._log_audit(
                cursor,
                AuditEventType.USER_DELETED,
                # A self hard-delete would reference the just-deleted user (FK).
                user_id=None if hard and actor_id == user_id else actor_id,
                details={"deleted_user_id": str(user_id), "hard": hard},
            )

            return True

    def update_last_login(self, user_id: UUID) -> None:
        """Update user's last login timestamp."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE public.users SET last_login_at = NOW() WHERE id = %s",
                (str(user_id),),
            )

    def link_supabase_id(self, user_id: UUID, supabase_id: UUID) -> None:
        """Link a Supabase ID to an existing user."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE public.users SET supabase_id = %s WHERE id = %s",
                (str(supabase_id), str(user_id)),
            )

    def sync_external_identity(
        self,
        external_id: UUID,
        email: str,
        display_name: Optional[str] = None,
        email_verified: bool = False,
    ) -> Optional[User]:
        """Sync a user authenticated by the identity provider, creating if necessary.

        ``external_id`` is the provider's user id. It is stored in the
        ``supabase_id`` column, whose name is kept for compatibility (CAT-196).

        An already-linked ``external_id`` always resolves directly. An unknown
        one is bound to an existing user with the same email ONLY when the
        provider vouches for the email (``email_verified``); otherwise the link
        is refused (returns None) and audit-logged (CAT-203). An empty email is
        always refused.
        """
        user = self.get_user_by_supabase_id(external_id)
        if user:
            return user

        email = (email or "").strip()
        if not email:
            self._audit_link_refused(external_id, email, "missing_email")
            return None

        # Check if user exists by email
        user = self.get_user_by_email(email)
        if user:
            if not email_verified:
                self._audit_link_refused(external_id, email, "email_not_verified")
                return None
            self.link_supabase_id(user.id, external_id)
            return self.get_user(user.id)  # type: ignore

        # Check if this is the first user (becomes super admin)
        with self._get_cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM users")
            count = cursor.fetchone()["count"]

        is_first_user = count == 0

        # Create new user
        user_create = UserCreate(
            email=email,
            display_name=display_name or email.split("@")[0],
            is_super_admin=is_first_user,
        )
        return self.create_user(user_create, supabase_id=external_id)

    def _audit_link_refused(self, external_id: UUID, email: str, reason: str) -> None:
        """Audit a refused identity link (CAT-203). Never raises into auth."""
        logger.warning("Identity link refused for %s: %s", external_id, reason)
        try:
            self.log_login_failure(
                email=email,
                reason=f"identity_link_refused:{reason}",
            )
        except Exception as e:  # audit must not turn a refusal into a 500
            logger.error("Failed to audit identity link refusal: %s", type(e).__name__)

    def sync_from_supabase(
        self,
        supabase_id: UUID,
        email: str,
        display_name: Optional[str] = None,
    ) -> Optional[User]:
        """Deprecated alias of :meth:`sync_external_identity` (CAT-196)."""
        return self.sync_external_identity(
            external_id=supabase_id, email=email, display_name=display_name
        )

    # =========================================================================
    # Group CRUD
    # =========================================================================

    def get_group(self, group_id: UUID) -> Optional[Group]:
        """Get a group by ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT g.id, g.name, g.description, g.role_id, g.is_idp_managed,
                       g.idp_source, g.created_at, g.updated_at
                FROM public.groups g
                WHERE g.id = %s
                """,
                (str(group_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None

            # Get the group's role if assigned
            role = None
            if row["role_id"]:
                role = self.get_role(row["role_id"])

            # Get override permissions
            permissions = self._get_group_permissions(cursor, group_id)

            # Get members
            cursor.execute(
                """
                SELECT u.id, u.email, u.display_name, u.is_active, u.is_super_admin,
                       u.is_idp_managed, u.setup_super_admin,
                       u.created_at, r.name as role_name,
                       ug.added_via, sp.display_name AS managed_by_provider
                FROM public.users u
                JOIN public.user_groups ug ON ug.user_id = u.id
                LEFT JOIN public.roles r ON r.id = u.role_id
                LEFT JOIN public.sso_providers sp ON ug.added_via = 'idp:' || sp.id::text
                WHERE ug.group_id = %s
                """,
                (str(group_id),),
            )
            members = [
                UserSummary(
                    id=m["id"],
                    email=m["email"],
                    display_name=m["display_name"],
                    is_active=m["is_active"],
                    is_super_admin=m["is_super_admin"],
                    role_name=m["role_name"],
                    is_idp_managed=bool(m.get("is_idp_managed")),
                    setup_super_admin=bool(m.get("setup_super_admin")),
                    added_via=m.get("added_via"),
                    managed_by_provider=m.get("managed_by_provider"),
                    created_at=m["created_at"],
                )
                for m in cursor.fetchall()
            ]

            return Group(
                id=row["id"],
                name=row["name"],
                description=row["description"],
                role_id=row["role_id"],
                role=role,
                permissions=permissions,
                members=members,
                is_idp_managed=row["is_idp_managed"] or False,
                idp_source=row["idp_source"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def get_all_groups(self) -> list[GroupSummary]:
        """Get all groups."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT g.id, g.name, g.description, g.role_id, g.created_at,
                       r.name as role_name,
                       (SELECT COUNT(*) FROM public.user_groups ug WHERE ug.group_id = g.id) as member_count
                FROM public.groups g
                LEFT JOIN public.roles r ON r.id = g.role_id
                ORDER BY g.name
                """
            )
            return [
                GroupSummary(
                    id=row["id"],
                    name=row["name"],
                    description=row["description"],
                    role_id=row["role_id"],
                    role_name=row["role_name"],
                    member_count=row["member_count"],
                    created_at=row["created_at"],
                )
                for row in cursor.fetchall()
            ]

    def create_group(self, group: GroupCreate, actor_id: Optional[UUID] = None) -> Group:
        """Create a new group."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO public.groups (name, description, role_id)
                VALUES (%s, %s, %s)
                RETURNING id
                """,
                (group.name, group.description, str(group.role_id) if group.role_id else None),
            )
            group_id = cursor.fetchone()["id"]

            # Insert override permissions
            for perm in group.permissions:
                cursor.execute(
                    """
                    INSERT INTO public.group_permissions (group_id, module, access)
                    VALUES (%s, %s, %s)
                    """,
                    (str(group_id), perm.module, perm.access.value),
                )

            # Add members
            for user_id in group.user_ids:
                cursor.execute(
                    "INSERT INTO public.user_groups (user_id, group_id) VALUES (%s, %s)",
                    (str(user_id), str(group_id)),
                )

            self._log_audit(
                cursor,
                AuditEventType.GROUP_CREATED,
                user_id=actor_id,
                details={
                    "group_name": group.name,
                    "role_id": str(group.role_id) if group.role_id else None,
                },
            )

        return self.get_group(group_id)  # type: ignore

    def update_group(
        self,
        group_id: UUID,
        update: GroupUpdate,
        actor_id: Optional[UUID] = None,
    ) -> Optional[Group]:
        """Update a group."""
        with self._get_cursor() as cursor:
            # Get current state for audit
            cursor.execute(
                "SELECT name, role_id FROM public.groups WHERE id = %s",
                (str(group_id),),
            )
            current = cursor.fetchone()
            if not current:
                return None

            old_role_id = current["role_id"]

            updates = []
            params: list[Any] = []

            if update.name is not None:
                updates.append("name = %s")
                params.append(update.name)
            if update.description is not None:
                updates.append("description = %s")
                params.append(update.description)

            # Handle role_id update (can be set to None explicitly)
            role_id_changed = False
            if "role_id" in update.model_fields_set:
                updates.append("role_id = %s")
                params.append(str(update.role_id) if update.role_id else None)
                role_id_changed = old_role_id != update.role_id

            if updates:
                params.append(str(group_id))
                cursor.execute(
                    f"UPDATE public.groups SET {', '.join(updates)} WHERE id = %s",
                    params,
                )

            # Update override permissions
            if update.permissions is not None:
                cursor.execute(
                    "DELETE FROM public.group_permissions WHERE group_id = %s",
                    (str(group_id),),
                )
                for perm in update.permissions:
                    cursor.execute(
                        """
                        INSERT INTO public.group_permissions (group_id, module, access)
                        VALUES (%s, %s, %s)
                        """,
                        (str(group_id), perm.module, perm.access.value),
                    )

            # Update members
            if update.user_ids is not None:
                # Diff, not delete-all + re-insert: kept rows keep their added_via (C7).
                keep = [str(u) for u in update.user_ids]
                cursor.execute(
                    "DELETE FROM public.user_groups WHERE group_id = %s AND NOT (user_id = ANY(%s::uuid[]))",
                    (str(group_id), keep),
                )
                for user_id in keep:
                    cursor.execute(
                        "INSERT INTO public.user_groups (user_id, group_id) VALUES (%s, %s) "
                        "ON CONFLICT (user_id, group_id) DO NOTHING",
                        (user_id, str(group_id)),
                    )

            # Log appropriate audit event
            change_flags = {
                "permissions_changed": update.permissions is not None,
                "members_changed": update.user_ids is not None,
            }
            if role_id_changed:
                new_role_id = update.role_id
                if new_role_id:
                    self._log_audit(
                        cursor,
                        AuditEventType.GROUP_ROLE_ASSIGNED,
                        user_id=actor_id,
                        details={
                            "group_id": str(group_id),
                            "old_role_id": str(old_role_id) if old_role_id else None,
                            "new_role_id": str(new_role_id),
                            **change_flags,
                        },
                    )
                else:
                    self._log_audit(
                        cursor,
                        AuditEventType.GROUP_ROLE_REMOVED,
                        user_id=actor_id,
                        details={
                            "group_id": str(group_id),
                            "old_role_id": str(old_role_id) if old_role_id else None,
                            **change_flags,
                        },
                    )
            else:
                self._log_audit(
                    cursor,
                    AuditEventType.GROUP_UPDATED,
                    user_id=actor_id,
                    details={"group_id": str(group_id), **change_flags},
                )

        return self.get_group(group_id)

    def delete_group(self, group_id: UUID, actor_id: Optional[UUID] = None) -> bool:
        """Delete a group."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT name FROM public.groups WHERE id = %s",
                (str(group_id),),
            )
            row = cursor.fetchone()
            if not row:
                return False

            cursor.execute("DELETE FROM public.groups WHERE id = %s", (str(group_id),))

            self._log_audit(
                cursor,
                AuditEventType.GROUP_DELETED,
                user_id=actor_id,
                details={"group_id": str(group_id), "group_name": row["name"]},
            )

            return True

    # =========================================================================
    # Service Account CRUD
    # =========================================================================

    def get_service_account(self, account_id: UUID) -> Optional[ServiceAccount]:
        """Get a service account by ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, name, description, key_prefix, role_id, is_active,
                       last_used_at, expires_at, created_by, created_at, updated_at
                FROM public.service_accounts WHERE id = %s
                """,
                (str(account_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None

            # Get permissions
            cursor.execute(
                "SELECT module, access FROM public.service_account_permissions WHERE service_account_id = %s",
                (str(account_id),),
            )
            permissions = [self._row_to_permission(r) for r in cursor.fetchall()]

            return ServiceAccount(
                id=row["id"],
                name=row["name"],
                description=row["description"],
                key_prefix=row["key_prefix"],
                role_id=row["role_id"],
                permissions=permissions,
                is_active=row["is_active"],
                last_used_at=row["last_used_at"],
                expires_at=row["expires_at"],
                created_by=row["created_by"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def get_service_account_by_prefix(self, prefix: str) -> Optional[tuple[ServiceAccount, str]]:
        """Get a service account by key prefix, returns account and key_hash."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, name, description, key_prefix, key_hash, role_id, is_active,
                       last_used_at, expires_at, created_by, created_at, updated_at
                FROM public.service_accounts WHERE key_prefix = %s
                """,
                (prefix,),
            )
            row = cursor.fetchone()
            if not row:
                return None

            # Get permissions
            cursor.execute(
                "SELECT module, access FROM public.service_account_permissions WHERE service_account_id = %s",
                (str(row["id"]),),
            )
            permissions = [self._row_to_permission(r) for r in cursor.fetchall()]

            account = ServiceAccount(
                id=row["id"],
                name=row["name"],
                description=row["description"],
                key_prefix=row["key_prefix"],
                role_id=row["role_id"],
                permissions=permissions,
                is_active=row["is_active"],
                last_used_at=row["last_used_at"],
                expires_at=row["expires_at"],
                created_by=row["created_by"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

            return account, row["key_hash"]

    def get_all_service_accounts(self) -> list[ServiceAccount]:
        """Get all service accounts."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, name, description, key_prefix, role_id, is_active,
                       last_used_at, expires_at, created_by, created_at, updated_at
                FROM public.service_accounts ORDER BY name
                """
            )
            accounts = []
            for row in cursor.fetchall():
                cursor.execute(
                    "SELECT module, access FROM public.service_account_permissions WHERE service_account_id = %s",
                    (str(row["id"]),),
                )
                permissions = [self._row_to_permission(r) for r in cursor.fetchall()]
                accounts.append(ServiceAccount(
                    id=row["id"],
                    name=row["name"],
                    description=row["description"],
                    key_prefix=row["key_prefix"],
                    role_id=row["role_id"],
                    permissions=permissions,
                    is_active=row["is_active"],
                    last_used_at=row["last_used_at"],
                    expires_at=row["expires_at"],
                    created_by=row["created_by"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                ))
            return accounts

    def create_service_account(
        self,
        account: ServiceAccountCreate,
        created_by: Optional[UUID] = None,
    ) -> ServiceAccountWithKey:
        """Create a new service account. Returns the account with the API key (shown once)."""
        full_key, key_prefix, key_hash = generate_api_key()

        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO public.service_accounts (name, description, key_prefix, key_hash, role_id, expires_at, created_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id, created_at, updated_at
                """,
                (
                    account.name,
                    account.description,
                    key_prefix,
                    key_hash,
                    str(account.role_id) if account.role_id else None,
                    account.expires_at,
                    str(created_by) if created_by else None,
                ),
            )
            row = cursor.fetchone()
            account_id = row["id"]

            # Insert permissions
            for perm in account.permissions:
                cursor.execute(
                    """
                    INSERT INTO public.service_account_permissions (service_account_id, module, access)
                    VALUES (%s, %s, %s)
                    """,
                    (str(account_id), perm.module, perm.access.value),
                )

            self._log_audit(
                cursor,
                AuditEventType.API_KEY_CREATED,
                user_id=created_by,
                details={"account_name": account.name},
            )

            return ServiceAccountWithKey(
                id=account_id,
                name=account.name,
                description=account.description,
                key_prefix=key_prefix,
                role_id=account.role_id,
                permissions=account.permissions,
                is_active=True,
                last_used_at=None,
                expires_at=account.expires_at,
                created_by=created_by,
                created_at=row["created_at"],
                updated_at=row["updated_at"],
                api_key=full_key,
            )

    def rotate_service_account_key(
        self,
        account_id: UUID,
        actor_id: Optional[UUID] = None,
    ) -> Optional[ServiceAccountWithKey]:
        """Rotate a service account's API key."""
        full_key, key_prefix, key_hash = generate_api_key()

        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE service_accounts
                SET key_prefix = %s, key_hash = %s
                WHERE id = %s
                RETURNING name
                """,
                (key_prefix, key_hash, str(account_id)),
            )
            row = cursor.fetchone()
            if not row:
                return None

            self._log_audit(
                cursor,
                AuditEventType.API_KEY_ROTATED,
                user_id=actor_id,
                service_account_id=account_id,
                details={"account_name": row["name"]},
            )

        account = self.get_service_account(account_id)
        if account:
            return ServiceAccountWithKey(
                **account.model_dump(),
                api_key=full_key,
            )
        return None

    def delete_service_account(
        self,
        account_id: UUID,
        actor_id: Optional[UUID] = None,
    ) -> bool:
        """Delete (revoke) a service account."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT name FROM public.service_accounts WHERE id = %s",
                (str(account_id),),
            )
            row = cursor.fetchone()
            if not row:
                return False

            # Audit first: auth_audit_log.service_account_id is an FK, so the
            # row must be written while the account still exists (CAT-244).
            # The FK is ON DELETE SET NULL, hence the id is also kept in details.
            self._log_audit(
                cursor,
                AuditEventType.API_KEY_REVOKED,
                user_id=actor_id,
                service_account_id=account_id,
                details={
                    "account_name": row["name"],
                    "service_account_id": str(account_id),
                },
            )

            cursor.execute(
                "DELETE FROM public.service_accounts WHERE id = %s",
                (str(account_id),),
            )

            return True

    def update_service_account_last_used(self, account_id: UUID) -> None:
        """Update last used timestamp for a service account."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE public.service_accounts SET last_used_at = NOW() WHERE id = %s",
                (str(account_id),),
            )

    def validate_api_key(self, api_key: str) -> Optional[CurrentUser]:
        """Validate an API key and return the associated user context."""
        from core.api_keys import extract_key_prefix, is_valid_key_format

        if not is_valid_key_format(api_key):
            return None

        prefix = extract_key_prefix(api_key)
        result = self.get_service_account_by_prefix(prefix)
        if not result:
            return None

        account, key_hash = result

        if not verify_api_key(api_key, key_hash):
            return None

        if not account.is_active:
            return None

        if account.expires_at and account.expires_at <= datetime.now(timezone.utc):
            return None

        # Update last used
        self.update_service_account_last_used(account.id)

        return self._service_account_to_current_user(account)

    def get_service_account_user(
        self, account_id: UUID, key_prefix: Optional[str] = None
    ) -> Optional[CurrentUser]:
        """Resolve an active, unexpired service account to its user context by id.

        Used for tokens minted for a service account (Iceberg OAuth shim,
        CAT-254), where possession of the key was already proven at mint time.
        Never creates anything; unknown/inactive/expired accounts give None.
        When ``key_prefix`` is given it must equal the account's CURRENT key
        prefix, so tokens minted from a since-rotated key stop resolving (L4).
        """
        account = self.get_service_account(account_id)
        if not account or not account.is_active:
            return None
        if key_prefix is not None and account.key_prefix != key_prefix:
            return None
        if account.expires_at and account.expires_at <= datetime.now(timezone.utc):
            return None
        self.update_service_account_last_used(account.id)
        return self._service_account_to_current_user(account)

    def _service_account_to_current_user(self, account: ServiceAccount) -> CurrentUser:
        """Build the CurrentUser for a service account (role + direct permissions)."""
        role_permissions: list[Permission] = []
        if account.role_id:
            role = self.get_role(account.role_id)
            if role:
                role_permissions = role.permissions

        effective_permissions = calculate_effective_permissions(
            user_role_permissions=role_permissions + account.permissions,
            group_roles=[],
            group_override_permissions=[],
            is_super_admin=False,
        )

        return CurrentUser(
            id=account.id,
            supabase_id=None,
            email=f"{account.name}@service-account.local",
            display_name=account.name,
            role=None,
            groups=[],
            is_super_admin=False,
            effective_permissions=effective_permissions,
            is_service_account=True,
        )

    # =========================================================================
    # Audit Log
    # =========================================================================

    def get_audit_log(
        self,
        event_type: Optional[AuditEventType] = None,
        user_id: Optional[UUID] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[AuthAuditLogItem], int]:
        """Get auth audit log entries."""
        with self._get_cursor() as cursor:
            where_clauses = []
            params: list[Any] = []

            if event_type:
                where_clauses.append("event_type = %s")
                params.append(event_type.value)
            if user_id:
                where_clauses.append("user_id = %s")
                params.append(str(user_id))

            where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

            cursor.execute(f"SELECT COUNT(*) FROM public.auth_audit_log {where_sql}", params)
            total = cursor.fetchone()["count"]

            params.extend([limit, offset])
            cursor.execute(
                f"""
                SELECT id, event_type, user_id, service_account_id, ip_address, user_agent, details, created_at
                FROM public.auth_audit_log
                {where_sql}
                ORDER BY created_at DESC
                LIMIT %s OFFSET %s
                """,
                params,
            )

            items = [
                AuthAuditLogItem(
                    id=row["id"],
                    event_type=AuditEventType(row["event_type"]),
                    user_id=row["user_id"],
                    service_account_id=row["service_account_id"],
                    ip_address=str(row["ip_address"]) if row["ip_address"] else None,
                    user_agent=row["user_agent"],
                    details=row["details"],
                    created_at=row["created_at"],
                )
                for row in cursor.fetchall()
            ]

            return items, total

    def log_login_success(
        self,
        user_id: UUID,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        email: Optional[str] = None,
    ) -> None:
        """Log a successful login (publishes user.login, CAT-198).

        ``user_id`` may be the identity-provider subject (what the login flow
        has) or a Catalyst user id. ``auth_audit_log.user_id`` references
        ``users.id``, so it is resolved here; an unsynced user is audited with
        no user_id and the subject kept in details (previously the insert
        failed on the foreign key and no login was ever audited).
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT id FROM public.users WHERE id = %s OR supabase_id = %s LIMIT 1",
                (str(user_id), str(user_id)),
            )
            row = cursor.fetchone()
            catalyst_id = row["id"] if row else None
            details = {"external_id": str(user_id)}
            if email:
                details["email"] = email
            self._log_audit(
                cursor,
                AuditEventType.LOGIN_SUCCESS,
                user_id=catalyst_id,
                ip_address=ip_address,
                user_agent=user_agent,
                details=details,
            )

    def log_password_reset(
        self,
        target_user_id: UUID,
        target_email: str,
        actor_id: Optional[UUID] = None,
    ) -> None:
        """Audit an administrator setting another user's password (publishes user.password_reset)."""
        with self._get_cursor() as cursor:
            self._log_audit(
                cursor,
                AuditEventType.PASSWORD_CHANGE,
                user_id=actor_id,
                details={"target_user_id": str(target_user_id), "target_email": target_email,
                         "reset_by_admin": True},
            )

    def log_login_failure(
        self,
        email: str,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> None:
        """Log a failed login attempt."""
        with self._get_cursor() as cursor:
            self._log_audit(
                cursor,
                AuditEventType.LOGIN_FAILURE,
                ip_address=ip_address,
                user_agent=user_agent,
                details={"email": email, "reason": reason},
            )

    def log_permission_denied(
        self,
        user_id: UUID,
        module: Module,
        required_access: AccessLevel,
        ip_address: Optional[str] = None,
    ) -> None:
        """Log a permission denied event."""
        with self._get_cursor() as cursor:
            self._log_audit(
                cursor,
                AuditEventType.PERMISSION_DENIED,
                user_id=user_id,
                ip_address=ip_address,
                details={"module": module, "required_access": required_access.value},
            )

    # =========================================================================
