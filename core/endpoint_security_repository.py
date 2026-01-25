"""Repository for endpoint security policy management."""

import logging
import threading
import time
from contextlib import contextmanager
from typing import Generator, Optional

import psycopg2
from psycopg2.extras import RealDictCursor

from models.endpoint_security import (
    ALL_MODULES,
    AuthMode,
    EndpointPolicy,
    EndpointPolicyAudit,
    EndpointPolicySummary,
    PROTECTED_MODULES,
)

logger = logging.getLogger(__name__)

# Cache TTL in seconds
CACHE_TTL = 30


class EndpointSecurityRepository:
    """Repository for endpoint security policy CRUD operations with caching.

    Note: Each worker process has its own cache instance. When a policy is
    updated by one worker, other workers will continue serving cached values
    for up to CACHE_TTL seconds. This is acceptable for this use case as
    endpoint security changes are infrequent administrative operations.
    """

    def __init__(self, connection_string: str):
        """Initialize the repository with a PostgreSQL connection string.

        Args:
            connection_string: PostgreSQL connection string
        """
        self._connection_string = connection_string
        self._cache: dict[str, tuple[AuthMode, float]] = {}  # module -> (auth_mode, timestamp)
        self._cache_lock = threading.Lock()

    @contextmanager
    def _get_cursor(self) -> Generator[RealDictCursor, None, None]:
        """Get a database cursor with automatic connection management."""
        conn = None
        try:
            conn = psycopg2.connect(self._connection_string)
            cursor = conn.cursor(cursor_factory=RealDictCursor)
            yield cursor
            conn.commit()
        except Exception as e:
            if conn:
                conn.rollback()
            logger.error(f"Database error: {e}")
            raise
        finally:
            if conn:
                conn.close()

    def invalidate_cache(self, module: Optional[str] = None) -> None:
        """Invalidate the cache for a specific module or all modules.

        Args:
            module: Module to invalidate, or None to invalidate all
        """
        with self._cache_lock:
            if module:
                self._cache.pop(module, None)
            else:
                self._cache.clear()

    def _is_cache_valid(self, module: str) -> bool:
        """Check if cache entry is still valid. Must be called with lock held."""
        if module not in self._cache:
            return False
        _, timestamp = self._cache[module]
        return (time.time() - timestamp) < CACHE_TTL

    def get_auth_mode(self, module: str) -> AuthMode:
        """Get the authentication mode for a module with caching.

        Args:
            module: Module name

        Returns:
            AuthMode for the module, defaults to KEY_AUTH if not found
        """
        # Check cache first (with lock)
        with self._cache_lock:
            if self._is_cache_valid(module):
                return self._cache[module][0]

        # Query database (outside lock to avoid blocking)
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT auth_mode FROM api_endpoint_policies WHERE module = %s",
                (module,),
            )
            row = cursor.fetchone()

            if row:
                auth_mode = AuthMode(row["auth_mode"])
            else:
                # Default to key_auth if module not found
                auth_mode = AuthMode.KEY_AUTH

        # Update cache (with lock)
        with self._cache_lock:
            self._cache[module] = (auth_mode, time.time())

        return auth_mode

    def get_all_policies(self) -> list[EndpointPolicySummary]:
        """Get all endpoint policies.

        Returns:
            List of endpoint policy summaries
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT module, auth_mode, description, updated_at, updated_by
                FROM api_endpoint_policies
                ORDER BY module
                """
            )
            rows = cursor.fetchall()

            policies = []
            for row in rows:
                policies.append(
                    EndpointPolicySummary(
                        module=row["module"],
                        auth_mode=AuthMode(row["auth_mode"]),
                        description=row["description"],
                        updated_at=row["updated_at"],
                        updated_by=row["updated_by"],
                        is_protected=row["module"] in PROTECTED_MODULES,
                    )
                )

            # Update cache while we have the data (with lock)
            with self._cache_lock:
                for policy in policies:
                    self._cache[policy.module] = (policy.auth_mode, time.time())

            return policies

    def get_policy(self, module: str) -> Optional[EndpointPolicy]:
        """Get a specific endpoint policy.

        Args:
            module: Module name

        Returns:
            EndpointPolicy or None if not found
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, module, auth_mode, description, created_at, updated_at, updated_by
                FROM api_endpoint_policies
                WHERE module = %s
                """,
                (module,),
            )
            row = cursor.fetchone()

            if row:
                return EndpointPolicy(
                    id=row["id"],
                    module=row["module"],
                    auth_mode=AuthMode(row["auth_mode"]),
                    description=row["description"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                    updated_by=row["updated_by"],
                )
            return None

    def update_policy(
        self,
        module: str,
        auth_mode: AuthMode,
        updated_by: str,
        ip_address: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> Optional[EndpointPolicy]:
        """Update an endpoint policy.

        Args:
            module: Module name
            auth_mode: New authentication mode
            updated_by: Who made the change
            ip_address: Client IP address
            reason: Reason for the change

        Returns:
            Updated EndpointPolicy or None if not found

        Raises:
            ValueError: If trying to set a protected module to no_auth
        """
        # Validate protected modules
        if module in PROTECTED_MODULES and auth_mode == AuthMode.NO_AUTH:
            raise ValueError(
                f"Module '{module}' is protected and cannot be set to no_auth"
            )

        # Validate module exists
        if module not in ALL_MODULES:
            raise ValueError(f"Unknown module: {module}")

        with self._get_cursor() as cursor:
            # Get current state for audit
            cursor.execute(
                "SELECT auth_mode FROM api_endpoint_policies WHERE module = %s",
                (module,),
            )
            current = cursor.fetchone()

            if not current:
                return None

            old_auth_mode = AuthMode(current["auth_mode"])

            # Update policy
            cursor.execute(
                """
                UPDATE api_endpoint_policies
                SET auth_mode = %s, updated_by = %s
                WHERE module = %s
                RETURNING id, module, auth_mode, description, created_at, updated_at, updated_by
                """,
                (auth_mode.value, updated_by, module),
            )
            row = cursor.fetchone()

            # Log to audit table
            cursor.execute(
                """
                INSERT INTO api_endpoint_policy_audit
                    (module, old_auth_mode, new_auth_mode, changed_by, ip_address, reason)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (module, old_auth_mode.value, auth_mode.value, updated_by, ip_address, reason),
            )

            # Invalidate cache for this module
            self.invalidate_cache(module)

            return EndpointPolicy(
                id=row["id"],
                module=row["module"],
                auth_mode=AuthMode(row["auth_mode"]),
                description=row["description"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
                updated_by=row["updated_by"],
            )

    def get_audit_log(
        self,
        module: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[EndpointPolicyAudit], int]:
        """Get audit log entries.

        Args:
            module: Optional module filter
            limit: Maximum entries to return
            offset: Offset for pagination

        Returns:
            Tuple of (audit entries, total count)
        """
        with self._get_cursor() as cursor:
            # Build query
            where_clause = ""
            params: list = []

            if module:
                where_clause = "WHERE module = %s"
                params.append(module)

            # Get total count
            cursor.execute(
                f"SELECT COUNT(*) FROM api_endpoint_policy_audit {where_clause}",
                params,
            )
            total = cursor.fetchone()["count"]

            # Get paginated results
            params.extend([limit, offset])
            cursor.execute(
                f"""
                SELECT id, module, old_auth_mode, new_auth_mode, changed_by,
                       changed_at, ip_address, reason
                FROM api_endpoint_policy_audit
                {where_clause}
                ORDER BY changed_at DESC
                LIMIT %s OFFSET %s
                """,
                params,
            )
            rows = cursor.fetchall()

            items = []
            for row in rows:
                items.append(
                    EndpointPolicyAudit(
                        id=row["id"],
                        module=row["module"],
                        old_auth_mode=AuthMode(row["old_auth_mode"]) if row["old_auth_mode"] else None,
                        new_auth_mode=AuthMode(row["new_auth_mode"]),
                        changed_by=row["changed_by"],
                        changed_at=row["changed_at"],
                        ip_address=row["ip_address"],
                        reason=row["reason"],
                    )
                )

            return items, total

    def bulk_update(
        self,
        updates: list[tuple[str, AuthMode]],
        updated_by: str,
        ip_address: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> tuple[int, list[str]]:
        """Bulk update multiple endpoint policies.

        Args:
            updates: List of (module, auth_mode) tuples
            updated_by: Who made the changes
            ip_address: Client IP address
            reason: Reason for the changes

        Returns:
            Tuple of (updated_count, skipped_modules)
        """
        updated_count = 0
        skipped_modules = []

        for module, auth_mode in updates:
            # Skip protected modules if trying to set to no_auth
            if module in PROTECTED_MODULES and auth_mode == AuthMode.NO_AUTH:
                skipped_modules.append(module)
                continue

            # Skip unknown modules
            if module not in ALL_MODULES:
                skipped_modules.append(module)
                continue

            try:
                result = self.update_policy(
                    module=module,
                    auth_mode=auth_mode,
                    updated_by=updated_by,
                    ip_address=ip_address,
                    reason=reason,
                )
                if result:
                    updated_count += 1
            except Exception as e:
                logger.warning(f"Failed to update policy for {module}: {e}")
                skipped_modules.append(module)

        return updated_count, skipped_modules
