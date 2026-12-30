"""Repository for personal API key management."""

import json
import logging
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterator, Optional, Sequence
from uuid import UUID

from psycopg2.extras import RealDictCursor

from core.api_keys import (
    APP_KEY_PREFIX,
    generate_api_key,
    generate_personal_api_key,
    verify_api_key,
)
from core.auth_events import after_commit, record_audit_event
from core.base_repository import BaseRepository
from core.permissions import calculate_effective_permissions
from models.auth import (
    AccessLevel,
    AuditEventType,
    CurrentUser,
    GroupSummary,
    MAX_PERSONAL_KEYS_PER_USER,
    PERSONAL_KEY_MAX_EXPIRATION_DAYS,
    Permission,
    PermissionMatrix,
    Role,
    UserApiKey,
    UserApiKeyCreate,
    UserApiKeyWithKey,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AppKeyPrincipal:
    """Who an application key speaks for, and all it may do: read ``tables``, or
    deploy models in ``deploy_project`` ("owner/repo")."""

    user: CurrentUser
    tables: frozenset[str] = frozenset()
    deploy_project: Optional[str] = None

# Tags instance-bound lake credentials minted for Foundry workspaces; these
# share user_api_keys with personal keys but never count toward the cap.
INSTANCE_KEY_DESCRIPTION = "instance-bound lake credential"
# A lake key outlives its Runtime's last renewal by at most this long. The compute
# reconciler renews it about once a day while the Runtime runs (CAT-381).
LAKE_KEY_TTL_HOURS = 24 * 7
LAKE_KEY_RENEW_EVERY_HOURS = 24


def _rows_to_permissions(rows: list[dict]) -> list[Permission]:
    """Convert permission rows to Permission models.

    Skips rows with malformed module keys or access levels (pydantic
    ValidationError subclasses ValueError).
    """
    permissions: list[Permission] = []
    for row in rows:
        try:
            permissions.append(
                Permission(module=row["module"], access=AccessLevel(row["access"]))
            )
        except ValueError:
            logger.warning(
                "Skipping permission row with invalid module key or access level: %s",
                row["module"],
            )
    return permissions


def _resolve_expires_at(expires_in_days: Optional[int]) -> Optional[datetime]:
    """Turn the requested lifetime into an absolute expiry.

    ``None`` means the key never expires (stored as NULL). Values outside
    1..PERSONAL_KEY_MAX_EXPIRATION_DAYS are rejected here as well as by the
    Pydantic model so that callers bypassing the API model stay safe.
    """
    if expires_in_days is None:
        return None
    if expires_in_days < 1 or expires_in_days > PERSONAL_KEY_MAX_EXPIRATION_DAYS:
        raise ValueError(
            f"Expiration must be between 1 and {PERSONAL_KEY_MAX_EXPIRATION_DAYS} days"
        )
    return datetime.now(timezone.utc) + timedelta(days=expires_in_days)


class UserApiKeysRepository(BaseRepository):
    """Repository for personal API key CRUD operations."""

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
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        details: Optional[dict] = None,
    ) -> None:
        """Log an authentication audit event."""
        cursor.execute(
            """
            INSERT INTO public.auth_audit_log (event_type, user_id, ip_address, user_agent, details)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (
                event_type.value,
                str(user_id) if user_id else None,
                ip_address,
                user_agent,
                json.dumps(details) if details else None,
            ),
        )
        # Identity event for this write; published after the transaction commits.
        record_audit_event(event_type, actor_id=user_id, details=details)

    def _row_to_user_api_key(self, row: dict) -> UserApiKey:
        """Convert a database row to a UserApiKey model."""
        return UserApiKey(
            id=row["id"],
            user_id=row["user_id"],
            name=row["name"],
            description=row["description"],
            key_prefix=row["key_prefix"],
            is_active=row["is_active"],
            last_used_at=row["last_used_at"],
            expires_at=row["expires_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def get_user_keys(self, user_id: UUID) -> list[UserApiKey]:
        """
        Get all API keys for a user.

        Args:
            user_id: The user's ID

        Returns:
            List of UserApiKey objects
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, user_id, name, description, key_prefix, is_active,
                       last_used_at, expires_at, created_at, updated_at
                FROM public.user_api_keys
                WHERE user_id = %s
                ORDER BY created_at DESC
                """,
                (str(user_id),),
            )
            return [self._row_to_user_api_key(row) for row in cursor.fetchall()]

    def get_active_key_count(self, user_id: UUID) -> int:
        """
        Get count of live personal keys for a user (the cap's input).

        Expired keys and instance-bound lake credentials are excluded:
        neither is revoked on expiry, so counting them locks users out.

        Args:
            user_id: The user's ID

        Returns:
            Number of active, unexpired personal keys
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT COUNT(*) as count
                FROM public.user_api_keys
                WHERE user_id = %s AND is_active = TRUE
                  AND (expires_at IS NULL OR expires_at > NOW())
                  AND description IS DISTINCT FROM %s
                """,
                (str(user_id), INSTANCE_KEY_DESCRIPTION),
            )
            return cursor.fetchone()["count"]

    def get_key(self, key_id: UUID, user_id: UUID) -> Optional[UserApiKey]:
        """
        Get a specific API key by ID for a user.

        Args:
            key_id: The key's ID
            user_id: The user's ID (for authorization)

        Returns:
            UserApiKey if found, None otherwise
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, user_id, name, description, key_prefix, is_active,
                       last_used_at, expires_at, created_at, updated_at
                FROM public.user_api_keys
                WHERE id = %s AND user_id = %s
                """,
                (str(key_id), str(user_id)),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return self._row_to_user_api_key(row)

    def get_key_by_prefix(self, prefix: str) -> Optional[tuple[UserApiKey, str, UUID]]:
        """
        Get a key by its prefix for validation.

        Args:
            prefix: The key prefix (pk_live_xxx...)

        Returns:
            Tuple of (UserApiKey, key_hash, owner_user_id) if found, None otherwise
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, user_id, name, description, key_prefix, key_hash, is_active,
                       last_used_at, expires_at, created_at, updated_at
                FROM public.user_api_keys
                WHERE key_prefix = %s
                  -- a limited (application) key never counts as a personal one
                  AND table_scope IS NULL AND deploy_project IS NULL
                """,
                (prefix,),
            )
            row = cursor.fetchone()
            if not row:
                return None

            key = UserApiKey(
                id=row["id"],
                user_id=row["user_id"],
                name=row["name"],
                description=row["description"],
                key_prefix=row["key_prefix"],
                is_active=row["is_active"],
                last_used_at=row["last_used_at"],
                expires_at=row["expires_at"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )
            return key, row["key_hash"], row["user_id"]

    def create_key(
        self,
        user_id: UUID,
        data: UserApiKeyCreate,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> UserApiKeyWithKey:
        """
        Create a new personal API key.

        Args:
            user_id: The user's ID
            data: Key creation data
            ip_address: Request IP address for audit
            user_agent: Request user agent for audit

        Returns:
            UserApiKeyWithKey with the full API key (shown once)

        Raises:
            ValueError: If max keys exceeded or expiration invalid
        """
        # Check key count
        active_count = self.get_active_key_count(user_id)
        if active_count >= MAX_PERSONAL_KEYS_PER_USER:
            raise ValueError(
                f"Maximum {MAX_PERSONAL_KEYS_PER_USER} active API keys allowed per user"
            )

        expires_at = _resolve_expires_at(data.expires_in_days)

        # Generate the key
        full_key, key_prefix, key_hash = generate_personal_api_key()

        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO public.user_api_keys (user_id, name, description, key_prefix, key_hash, expires_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id, created_at, updated_at
                """,
                (
                    str(user_id),
                    data.name,
                    data.description,
                    key_prefix,
                    key_hash,
                    expires_at,
                ),
            )
            row = cursor.fetchone()

            self._log_audit(
                cursor,
                AuditEventType.PERSONAL_KEY_CREATED,
                user_id=user_id,
                ip_address=ip_address,
                user_agent=user_agent,
                details={"key_name": data.name, "key_prefix": key_prefix},
            )

            return UserApiKeyWithKey(
                id=row["id"],
                user_id=user_id,
                name=data.name,
                description=data.description,
                key_prefix=key_prefix,
                is_active=True,
                last_used_at=None,
                expires_at=expires_at,
                created_at=row["created_at"],
                updated_at=row["updated_at"],
                api_key=full_key,
            )

    def rotate_key(
        self,
        key_id: UUID,
        user_id: UUID,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Optional[UserApiKeyWithKey]:
        """
        Rotate an existing API key (generate new secret).

        Args:
            key_id: The key's ID
            user_id: The user's ID (for authorization)
            ip_address: Request IP address for audit
            user_agent: Request user agent for audit

        Returns:
            UserApiKeyWithKey with new API key if found, None otherwise
        """
        # Check key exists and belongs to user
        existing = self.get_key(key_id, user_id)
        if not existing:
            return None

        if not existing.is_active:
            raise ValueError("Cannot rotate an inactive key")

        # Generate new key
        full_key, key_prefix, key_hash = generate_personal_api_key()

        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE public.user_api_keys
                SET key_prefix = %s, key_hash = %s, updated_at = NOW()
                WHERE id = %s AND user_id = %s
                  -- rotating makes a personal key: it would drop an application's limits
                  AND table_scope IS NULL AND deploy_project IS NULL
                RETURNING updated_at
                """,
                (key_prefix, key_hash, str(key_id), str(user_id)),
            )
            row = cursor.fetchone()
            if not row:
                raise ValueError("An application's key cannot be rotated. Restart the application to get a new one.")

            self._log_audit(
                cursor,
                AuditEventType.PERSONAL_KEY_ROTATED,
                user_id=user_id,
                ip_address=ip_address,
                user_agent=user_agent,
                details={"key_id": str(key_id), "key_name": existing.name, "key_prefix": key_prefix},
            )

            return UserApiKeyWithKey(
                id=existing.id,
                user_id=existing.user_id,
                name=existing.name,
                description=existing.description,
                key_prefix=key_prefix,
                is_active=True,
                last_used_at=existing.last_used_at,
                expires_at=existing.expires_at,
                created_at=existing.created_at,
                updated_at=row["updated_at"],
                api_key=full_key,
            )

    def revoke_key(
        self,
        key_id: UUID,
        user_id: UUID,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> bool:
        """
        Revoke (soft delete) an API key.

        Args:
            key_id: The key's ID
            user_id: The user's ID (for authorization)
            ip_address: Request IP address for audit
            user_agent: Request user agent for audit

        Returns:
            True if revoked, False if not found
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE public.user_api_keys
                SET is_active = FALSE, updated_at = NOW()
                WHERE id = %s AND user_id = %s
                RETURNING name
                """,
                (str(key_id), str(user_id)),
            )
            row = cursor.fetchone()
            if not row:
                return False

            self._log_audit(
                cursor,
                AuditEventType.PERSONAL_KEY_REVOKED,
                user_id=user_id,
                ip_address=ip_address,
                user_agent=user_agent,
                details={"key_id": str(key_id), "key_name": row["name"]},
            )

            return True

    def revoke_all_user_keys(
        self,
        user_id: UUID,
        reason: str = "manual",
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        changed_by: Optional[UUID] = None,
    ) -> int:
        """
        Revoke every key that carries the user's own rights (e.g., on password
        change): personal keys and the lake keys of their development Runtimes.

        Application keys (``table_scope`` or ``deploy_project`` set, CAT-384) are
        kept. They can only read the tables an application declares or deploy to
        one project, and revoking them would stop applications other people use.

        Args:
            user_id: The user's ID
            reason: Reason for revocation (e.g., "password_change")
            ip_address: Request IP address for audit
            user_agent: Request user agent for audit
            changed_by: Who caused it, when that is not the user (audit)

        Returns:
            Number of keys revoked
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE public.user_api_keys
                SET is_active = FALSE, updated_at = NOW()
                WHERE user_id = %s AND is_active = TRUE
                  AND table_scope IS NULL AND deploy_project IS NULL
                """,
                (str(user_id),),
            )
            count = cursor.rowcount

            if count > 0:
                event_type = (
                    AuditEventType.PERSONAL_KEYS_REVOKED_PASSWORD_CHANGE
                    if reason == "password_change"
                    else AuditEventType.PERSONAL_KEY_REVOKED
                )
                self._log_audit(
                    cursor,
                    event_type,
                    user_id=user_id,
                    ip_address=ip_address,
                    user_agent=user_agent,
                    details={"reason": reason, "keys_revoked": count,
                             **({"changed_by": str(changed_by)} if changed_by else {})},
                )

            return count

    def update_last_used(self, key_id: UUID) -> None:
        """Update the last_used_at timestamp for a key."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE public.user_api_keys
                SET last_used_at = NOW()
                WHERE id = %s
                """,
                (str(key_id),),
            )

    def get_keys_expiring_soon(self, days: int = 3) -> list[tuple[UserApiKey, str]]:
        """
        Get keys expiring within the specified number of days.

        Useful for notification systems.

        Args:
            days: Number of days to look ahead

        Returns:
            List of (UserApiKey, user_email) tuples
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT k.id, k.user_id, k.name, k.description, k.key_prefix, k.is_active,
                       k.last_used_at, k.expires_at, k.created_at, k.updated_at,
                       u.email
                FROM public.user_api_keys k
                JOIN public.users u ON u.id = k.user_id
                WHERE k.is_active = TRUE
                  AND k.expires_at <= NOW() + make_interval(days => %s)
                  AND k.expires_at > NOW()
                ORDER BY k.expires_at ASC
                """,
                (days,),
            )
            return [
                (self._row_to_user_api_key(row), row["email"])
                for row in cursor.fetchall()
            ]

    def validate_personal_key(self, api_key: str) -> Optional[CurrentUser]:
        """
        Validate a personal API key and return the user context.

        Important: Personal keys NEVER have super admin access and
        always exclude user_management module.

        Args:
            api_key: The full API key to validate

        Returns:
            CurrentUser with restricted permissions if valid, None otherwise
        """
        from core.api_keys import extract_key_prefix, is_personal_key

        if not is_personal_key(api_key):
            return None

        prefix = extract_key_prefix(api_key)
        result = self.get_key_by_prefix(prefix)
        if not result:
            return None

        key, key_hash, owner_user_id = result

        if not verify_api_key(api_key, key_hash):
            return None

        if not key.is_active:
            return None

        if key.expires_at and key.expires_at < datetime.now(timezone.utc):
            return None

        # Update last used
        self.update_last_used(key.id)

        return self.restricted_user_context(owner_user_id)

    def validate_app_key(self, api_key: str) -> Optional[AppKeyPrincipal]:
        """The owner (as a personal key would see them) and the limits
        of an application key, or None when it is not a live one (CAT-384)."""
        from core.api_keys import extract_key_prefix, is_app_key

        if not is_app_key(api_key):
            return None
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, user_id, key_hash, table_scope, deploy_project FROM public.user_api_keys
                WHERE key_prefix = %s AND is_active
                  AND (expires_at IS NULL OR expires_at > NOW())
                """,
                (extract_key_prefix(api_key),),
            )
            row = cursor.fetchone()
        if not row or not (row["table_scope"] or row["deploy_project"]):
            return None
        if not verify_api_key(api_key, row["key_hash"]):
            return None
        self.update_last_used(row["id"])
        user = self.restricted_user_context(row["user_id"])
        if user is None:
            return None
        return AppKeyPrincipal(user=user, tables=frozenset(t.lower() for t in row["table_scope"] or ()),
                               deploy_project=row["deploy_project"])

    def restricted_user_context(self, owner_user_id: UUID | str) -> Optional[CurrentUser]:
        """The principal a credential of this person's gets when it must not
        carry their full rights: never super admin, never ``user_management``.

        The rule for personal keys, and for MCP sign-in tokens (CAT-357), which
        narrow the result further by scope. None when the person does not exist
        or is deactivated.
        """
        # Get user details for permissions
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT u.id, u.supabase_id, u.email, u.display_name, u.role_id,
                       u.is_active, u.is_super_admin
                FROM public.users u
                WHERE u.id = %s
                """,
                (str(owner_user_id),),
            )
            user_row = cursor.fetchone()
            if not user_row:
                return None

            if not user_row["is_active"]:
                return None

            # Get role permissions
            role_permissions: list[Permission] = []
            role: Optional[Role] = None
            if user_row["role_id"]:
                cursor.execute(
                    """
                    SELECT r.id, r.name, r.description, r.is_default, r.created_at, r.updated_at
                    FROM public.roles r WHERE r.id = %s
                    """,
                    (str(user_row["role_id"]),),
                )
                role_row = cursor.fetchone()
                if role_row:
                    cursor.execute(
                        "SELECT module, access FROM public.role_permissions WHERE role_id = %s",
                        (str(user_row["role_id"]),),
                    )
                    role_permissions = _rows_to_permissions(cursor.fetchall())
                    role = Role(
                        id=role_row["id"],
                        name=role_row["name"],
                        description=role_row["description"],
                        is_default=role_row["is_default"],
                        permissions=role_permissions,
                        created_at=role_row["created_at"],
                        updated_at=role_row["updated_at"],
                    )

            # Get the groups the user belongs to, including each group's
            # assigned role (members inherit the group role's permissions).
            cursor.execute(
                """
                SELECT g.id, g.name, g.description, g.role_id, g.created_at
                FROM public.groups g
                JOIN public.user_groups ug ON ug.group_id = g.id
                WHERE ug.user_id = %s
                """,
                (str(owner_user_id),),
            )
            group_rows = cursor.fetchall()

            groups: list[GroupSummary] = []
            group_roles: list[Optional[Role]] = []
            group_override_permissions: list[list[Permission]] = []

            for g in group_rows:
                groups.append(
                    GroupSummary(
                        id=g["id"],
                        name=g["name"],
                        description=g["description"],
                        created_at=g["created_at"],
                    )
                )

                # The group's assigned role and its permissions (primary GBAC
                # mechanism). May be None if the group has no role.
                group_role: Optional[Role] = None
                if g["role_id"]:
                    cursor.execute(
                        """
                        SELECT r.id, r.name, r.description, r.is_default,
                               r.created_at, r.updated_at
                        FROM public.roles r WHERE r.id = %s
                        """,
                        (str(g["role_id"]),),
                    )
                    group_role_row = cursor.fetchone()
                    if group_role_row:
                        cursor.execute(
                            "SELECT module, access FROM public.role_permissions WHERE role_id = %s",
                            (str(g["role_id"]),),
                        )
                        group_role = Role(
                            id=group_role_row["id"],
                            name=group_role_row["name"],
                            description=group_role_row["description"],
                            is_default=group_role_row["is_default"],
                            permissions=_rows_to_permissions(cursor.fetchall()),
                            created_at=group_role_row["created_at"],
                            updated_at=group_role_row["updated_at"],
                        )
                group_roles.append(group_role)

                # Group-specific permission overrides.
                cursor.execute(
                    "SELECT module, access FROM public.group_permissions WHERE group_id = %s",
                    (str(g["id"]),),
                )
                group_override_permissions.append(_rows_to_permissions(cursor.fetchall()))

            # Calculate effective permissions (GBAC model).
            # IMPORTANT: Personal keys are NEVER super admin.
            effective_permissions = calculate_effective_permissions(
                user_role_permissions=role_permissions,
                group_roles=group_roles,
                group_override_permissions=group_override_permissions,
                is_super_admin=False,  # Never super admin for personal keys
            )

            # IMPORTANT: Always exclude user_management for personal keys.
            # All other modules are preserved from the calculated matrix.
            effective_permissions = PermissionMatrix(
                {
                    **effective_permissions.root,
                    "user_management": AccessLevel.NONE,  # Always excluded
                }
            )

            return CurrentUser(
                id=user_row["id"],
                supabase_id=user_row["supabase_id"],
                email=user_row["email"],
                display_name=user_row["display_name"],
                role=role,
                groups=groups,
                is_super_admin=False,  # Never super admin for personal keys
                effective_permissions=effective_permissions,
                is_service_account=False,  # This is a user key, not service account
            )


    # -- Instance-scoped keys (compute workspaces; WS 69a85b02) ------------
    # Bypass the personal-key cap and audit as instance credentials. These
    # are user-bound (so Shield enforces per-user), short-lived, and swept
    # by the compute service on resume/delete.

    def create_instance_key(
        self, user_id: UUID, name: str, expires_in_hours: int = 24,
        tables: Optional[Sequence[str]] = None, deploy_project: Optional[str] = None,
    ) -> tuple[str, UUID]:
        """Mint a user-bound key for a running instance. Returns
        (full_key, key_id). Not subject to MAX_PERSONAL_KEYS_PER_USER.

        With ``tables`` it is an application key (ak_live_) that can only read
        those tables, and with ``deploy_project`` one that can only deploy models
        there; with neither, a pk_live_ key with the owner's rights."""
        if tables is not None and not tables:
            raise ValueError("an application key needs at least one table")
        full_key, key_prefix, key_hash = (
            generate_api_key(prefix=APP_KEY_PREFIX) if tables or deploy_project
            else generate_personal_api_key())
        expires_at = datetime.now(timezone.utc) + timedelta(hours=expires_in_hours)
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO public.user_api_keys
                    (user_id, name, description, key_prefix, key_hash, expires_at, table_scope,
                     deploy_project)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (str(user_id), name, INSTANCE_KEY_DESCRIPTION,
                 key_prefix, key_hash, expires_at, list(tables) if tables else None,
                 deploy_project),
            )
            key_id = cursor.fetchone()["id"]
        return full_key, key_id

    def deactivate_key_by_id(self, key_id: UUID) -> bool:
        """Admin revoke by id (no user check) — for instance key rotation/
        deletion where the caller is the compute service, not the user."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE public.user_api_keys SET is_active = FALSE, updated_at = NOW() "
                "WHERE id = %s RETURNING id",
                (str(key_id),),
            )
            return cursor.fetchone() is not None
