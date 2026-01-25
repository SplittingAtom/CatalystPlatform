"""Repository for Functions module database operations."""

import json
import logging
from contextlib import contextmanager
from typing import Any, Generator, Optional
from uuid import UUID

import psycopg2
from psycopg2.extras import RealDictCursor

from models.functions import (
    ChangeType,
    Function,
    FunctionCreate,
    FunctionExecution,
    FunctionGroupAccess,
    FunctionListFilters,
    FunctionListResponse,
    FunctionParameter,
    FunctionStatus,
    FunctionSummary,
    FunctionUpdate,
    FunctionVersion,
    FunctionVisibility,
)

logger = logging.getLogger(__name__)


class FunctionsRepository:
    """Repository for Function CRUD operations."""

    def __init__(self, connection_string: str):
        """Initialize the repository with a PostgreSQL connection string.

        Args:
            connection_string: PostgreSQL connection string
        """
        self._connection_string = connection_string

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

    # =========================================================================
    # Function CRUD
    # =========================================================================

    def create_function(
        self,
        func: FunctionCreate,
        owner_id: UUID,
    ) -> Function:
        """Create a new function."""
        with self._get_cursor() as cursor:
            # Convert parameters to JSON
            params_json = json.dumps([p.model_dump() for p in func.parameters])

            # Create the function
            cursor.execute(
                """
                INSERT INTO functions (name, description, code, parameters, return_type,
                                       visibility, owner_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id, name, description, code, parameters, return_type, status,
                          visibility, owner_id, version, execution_count, last_executed_at,
                          created_at, updated_at
                """,
                (
                    func.name,
                    func.description,
                    func.code,
                    params_json,
                    func.return_type,
                    func.visibility.value,
                    str(owner_id),
                ),
            )
            func_row = cursor.fetchone()
            function_id = func_row["id"]

            # Add group access if visibility is group
            groups = []
            if func.visibility == FunctionVisibility.GROUP and func.group_ids:
                groups = self._set_group_access(cursor, function_id, func.group_ids, owner_id)

            # Save initial version
            self._save_version(
                cursor,
                function_id,
                1,
                func.code,
                params_json,
                ChangeType.CREATE,
                owner_id,
            )

            # Get owner info
            owner_name = self._get_user_name(cursor, owner_id)

            return Function(
                id=func_row["id"],
                name=func_row["name"],
                description=func_row["description"],
                code=func_row["code"],
                parameters=self._parse_parameters(func_row["parameters"]),
                return_type=func_row["return_type"],
                status=FunctionStatus(func_row["status"]),
                visibility=FunctionVisibility(func_row["visibility"]),
                groups=groups,
                owner_id=func_row["owner_id"],
                owner_name=owner_name,
                version=func_row["version"],
                execution_count=func_row["execution_count"],
                last_executed_at=func_row["last_executed_at"],
                created_at=func_row["created_at"],
                updated_at=func_row["updated_at"],
            )

    def get_function(
        self,
        function_id: UUID,
        user_id: Optional[UUID] = None,
    ) -> Optional[Function]:
        """Get a function by ID with visibility check."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT f.id, f.name, f.description, f.code, f.parameters, f.return_type,
                       f.status, f.visibility, f.owner_id, f.version, f.execution_count,
                       f.last_executed_at, f.created_at, f.updated_at,
                       u.display_name as owner_name
                FROM functions f
                LEFT JOIN public.users u ON u.id = f.owner_id
                WHERE f.id = %s
                """,
                (str(function_id),),
            )
            func_row = cursor.fetchone()
            if not func_row:
                return None

            # Check visibility
            if user_id and not self._can_view_function(cursor, user_id, func_row):
                return None

            # Get group access
            groups = self._get_group_access(cursor, function_id)

            return Function(
                id=func_row["id"],
                name=func_row["name"],
                description=func_row["description"],
                code=func_row["code"],
                parameters=self._parse_parameters(func_row["parameters"]),
                return_type=func_row["return_type"],
                status=FunctionStatus(func_row["status"]),
                visibility=FunctionVisibility(func_row["visibility"]),
                groups=groups,
                owner_id=func_row["owner_id"],
                owner_name=func_row["owner_name"],
                version=func_row["version"],
                execution_count=func_row["execution_count"],
                last_executed_at=func_row["last_executed_at"],
                created_at=func_row["created_at"],
                updated_at=func_row["updated_at"],
            )

    def list_functions(
        self,
        filters: FunctionListFilters,
        user_id: UUID,
    ) -> FunctionListResponse:
        """List functions with filters."""
        with self._get_cursor() as cursor:
            conditions = []
            params: list[Any] = []

            # Scope filtering
            if filters.scope == "my":
                conditions.append("f.owner_id = %s")
                params.append(str(user_id))
            elif filters.scope == "group":
                conditions.append(
                    """
                    f.visibility = 'group' AND EXISTS (
                        SELECT 1 FROM function_group_access fga
                        JOIN user_groups ug ON ug.group_id = fga.group_id
                        WHERE fga.function_id = f.id AND ug.user_id = %s
                    )
                """
                )
                params.append(str(user_id))
            elif filters.scope == "public":
                conditions.append("f.visibility = 'public'")
            elif filters.scope == "all":
                # Show all functions visible to user (owned, group access, or public)
                conditions.append(
                    """
                    (f.owner_id = %s OR f.visibility = 'public' OR
                     (f.visibility = 'group' AND EXISTS (
                         SELECT 1 FROM function_group_access fga
                         JOIN user_groups ug ON ug.group_id = fga.group_id
                         WHERE fga.function_id = f.id AND ug.user_id = %s
                     )))
                """
                )
                params.extend([str(user_id), str(user_id)])

            # Status filtering
            if filters.status:
                conditions.append("f.status = %s")
                params.append(filters.status.value)

            # Search filtering
            if filters.search:
                conditions.append(
                    """
                    to_tsvector('english', coalesce(f.name, '') || ' ' ||
                                coalesce(f.description, '') || ' ' || coalesce(f.code, ''))
                    @@ plainto_tsquery('english', %s)
                """
                )
                params.append(filters.search)

            where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

            # Sorting
            sort_column = {
                "updated": "f.updated_at",
                "created": "f.created_at",
                "name": "f.name",
                "executions": "f.execution_count",
            }.get(filters.sort_by, "f.updated_at")
            sort_order = "DESC" if filters.sort_order == "desc" else "ASC"

            # Get total count
            cursor.execute(
                f"SELECT COUNT(*) FROM functions f {where_clause}",
                params,
            )
            total = cursor.fetchone()["count"]

            # Get paginated results
            offset = (filters.page - 1) * filters.limit
            query_params = params + [filters.limit, offset]

            cursor.execute(
                f"""
                SELECT f.id, f.name, f.description, f.status, f.visibility, f.return_type,
                       f.owner_id, f.version, f.execution_count, f.last_executed_at,
                       f.created_at, f.updated_at, f.parameters,
                       u.display_name as owner_name
                FROM functions f
                LEFT JOIN public.users u ON u.id = f.owner_id
                {where_clause}
                ORDER BY {sort_column} {sort_order}
                LIMIT %s OFFSET %s
                """,
                query_params,
            )
            rows = cursor.fetchall()

            functions = []
            for row in rows:
                params_list = self._parse_parameters(row["parameters"])
                functions.append(
                    FunctionSummary(
                        id=row["id"],
                        name=row["name"],
                        description=row["description"],
                        status=FunctionStatus(row["status"]),
                        visibility=FunctionVisibility(row["visibility"]),
                        parameter_count=len(params_list),
                        return_type=row["return_type"],
                        owner_id=row["owner_id"],
                        owner_name=row["owner_name"],
                        version=row["version"],
                        execution_count=row["execution_count"],
                        last_executed_at=row["last_executed_at"],
                        created_at=row["created_at"],
                        updated_at=row["updated_at"],
                    )
                )

            return FunctionListResponse(
                functions=functions,
                total=total,
                page=filters.page,
                limit=filters.limit,
                has_more=(filters.page * filters.limit) < total,
            )

    def update_function(
        self,
        function_id: UUID,
        update: FunctionUpdate,
        user_id: UUID,
    ) -> Optional[Function]:
        """Update a function."""
        with self._get_cursor() as cursor:
            # Get current function and verify ownership
            cursor.execute(
                """SELECT owner_id, name, description, code, parameters, return_type,
                          status, visibility, version
                FROM functions WHERE id = %s""",
                (str(function_id),),
            )
            current = cursor.fetchone()
            if not current:
                return None
            if str(current["owner_id"]) != str(user_id):
                return None

            # Build update values
            new_name = update.name if update.name is not None else current["name"]
            new_description = (
                update.description if update.description is not None else current["description"]
            )
            new_code = update.code if update.code is not None else current["code"]
            new_params = (
                json.dumps([p.model_dump() for p in update.parameters])
                if update.parameters is not None
                else json.dumps(current["parameters"]) if current["parameters"] else "[]"
            )
            new_return_type = (
                update.return_type if update.return_type is not None else current["return_type"]
            )
            new_status = (
                update.status.value if update.status is not None else current["status"]
            )
            new_visibility = (
                update.visibility.value
                if update.visibility is not None
                else current["visibility"]
            )

            # Update function
            cursor.execute(
                """
                UPDATE functions
                SET name = %s, description = %s, code = %s, parameters = %s,
                    return_type = %s, status = %s, visibility = %s
                WHERE id = %s
                RETURNING id, name, description, code, parameters, return_type, status,
                          visibility, owner_id, version, execution_count, last_executed_at,
                          created_at, updated_at
                """,
                (
                    new_name,
                    new_description,
                    new_code,
                    new_params,
                    new_return_type,
                    new_status,
                    new_visibility,
                    str(function_id),
                ),
            )
            func_row = cursor.fetchone()

            # Update group access if provided
            if update.group_ids is not None:
                self._set_group_access(cursor, function_id, update.group_ids, user_id)

            # Save version if code or parameters changed
            if update.code is not None or update.parameters is not None:
                self._save_version(
                    cursor,
                    function_id,
                    func_row["version"],
                    new_code,
                    new_params,
                    ChangeType.UPDATE,
                    user_id,
                    update.change_reason,
                )

            # Get remaining data
            groups = self._get_group_access(cursor, function_id)
            owner_name = self._get_user_name(cursor, user_id)

            return Function(
                id=func_row["id"],
                name=func_row["name"],
                description=func_row["description"],
                code=func_row["code"],
                parameters=self._parse_parameters(func_row["parameters"]),
                return_type=func_row["return_type"],
                status=FunctionStatus(func_row["status"]),
                visibility=FunctionVisibility(func_row["visibility"]),
                groups=groups,
                owner_id=func_row["owner_id"],
                owner_name=owner_name,
                version=func_row["version"],
                execution_count=func_row["execution_count"],
                last_executed_at=func_row["last_executed_at"],
                created_at=func_row["created_at"],
                updated_at=func_row["updated_at"],
            )

    def delete_function(self, function_id: UUID, user_id: UUID) -> bool:
        """Delete a function (owner only)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM functions WHERE id = %s AND owner_id = %s RETURNING id",
                (str(function_id), str(user_id)),
            )
            return cursor.fetchone() is not None

    def is_owner(self, function_id: UUID, user_id: UUID) -> bool:
        """Check if user is the owner of a function."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT 1 FROM functions WHERE id = %s AND owner_id = %s",
                (str(function_id), str(user_id)),
            )
            return cursor.fetchone() is not None

    def can_invoke(self, function_id: UUID, user_id: Optional[UUID] = None) -> bool:
        """Check if a function can be invoked by user."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT f.status, f.visibility, f.owner_id
                FROM functions f WHERE f.id = %s""",
                (str(function_id),),
            )
            row = cursor.fetchone()
            if not row:
                return False

            # Must be enabled
            if row["status"] != "enabled":
                return False

            # Owner can always invoke
            if user_id and str(row["owner_id"]) == str(user_id):
                return True

            # Check visibility
            visibility = row["visibility"]
            if visibility == "public":
                return True
            elif visibility == "group" and user_id:
                cursor.execute(
                    """
                    SELECT 1 FROM function_group_access fga
                    JOIN user_groups ug ON ug.group_id = fga.group_id
                    WHERE fga.function_id = %s AND ug.user_id = %s
                    LIMIT 1
                    """,
                    (str(function_id), str(user_id)),
                )
                return cursor.fetchone() is not None

            return False

    # =========================================================================
    # Version History
    # =========================================================================

    def get_versions(
        self,
        function_id: UUID,
        limit: int = 50,
    ) -> list[FunctionVersion]:
        """Get version history for a function."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT fv.id, fv.function_id, fv.version, fv.code, fv.parameters,
                       fv.change_type, fv.changed_by, fv.changed_at, fv.change_reason,
                       u.display_name as changed_by_name
                FROM function_versions fv
                LEFT JOIN public.users u ON u.id = fv.changed_by
                WHERE fv.function_id = %s
                ORDER BY fv.version DESC
                LIMIT %s
                """,
                (str(function_id), limit),
            )
            rows = cursor.fetchall()

            return [
                FunctionVersion(
                    id=row["id"],
                    function_id=row["function_id"],
                    version=row["version"],
                    code=row["code"],
                    parameters=self._parse_parameters(row["parameters"]),
                    change_type=ChangeType(row["change_type"]),
                    changed_by=row["changed_by"],
                    changed_by_name=row["changed_by_name"],
                    changed_at=row["changed_at"],
                    change_reason=row["change_reason"],
                )
                for row in rows
            ]

    def restore_version(
        self,
        function_id: UUID,
        version: int,
        user_id: UUID,
        reason: Optional[str] = None,
    ) -> Optional[Function]:
        """Restore a function to a specific version."""
        with self._get_cursor() as cursor:
            # Verify ownership
            cursor.execute(
                "SELECT owner_id FROM functions WHERE id = %s",
                (str(function_id),),
            )
            func = cursor.fetchone()
            if not func or str(func["owner_id"]) != str(user_id):
                return None

            # Get target version
            cursor.execute(
                """SELECT code, parameters
                FROM function_versions WHERE function_id = %s AND version = %s""",
                (str(function_id), version),
            )
            target = cursor.fetchone()
            if not target:
                return None

            # Update function with version data
            cursor.execute(
                """
                UPDATE functions
                SET code = %s, parameters = %s
                WHERE id = %s
                RETURNING version
                """,
                (target["code"], target["parameters"], str(function_id)),
            )
            new_version = cursor.fetchone()["version"]

            # Save restore version
            self._save_version(
                cursor,
                function_id,
                new_version,
                target["code"],
                target["parameters"],
                ChangeType.RESTORE,
                user_id,
                reason or f"Restored to version {version}",
            )

            # Return updated function
            return self.get_function(function_id, user_id)

    # =========================================================================
    # Execution Logging
    # =========================================================================

    def log_execution(
        self,
        function_id: UUID,
        executed_by: Optional[UUID],
        parameters: Optional[dict[str, Any]],
        result_type: str,
        result_preview: Optional[str],
        row_count: Optional[int],
        execution_time_ms: int,
        error_message: Optional[str] = None,
    ) -> None:
        """Log a function execution."""
        with self._get_cursor() as cursor:
            # Insert execution log
            cursor.execute(
                """
                INSERT INTO function_executions
                    (function_id, executed_by, parameters, result_type, result_preview,
                     row_count, execution_time_ms, error_message)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    str(function_id),
                    str(executed_by) if executed_by else None,
                    json.dumps(parameters) if parameters else None,
                    result_type,
                    result_preview[:1024] if result_preview else None,
                    row_count,
                    execution_time_ms,
                    error_message[:1000] if error_message else None,
                ),
            )

            # Update function execution stats
            cursor.execute(
                """
                UPDATE functions
                SET execution_count = execution_count + 1,
                    last_executed_at = NOW()
                WHERE id = %s
                """,
                (str(function_id),),
            )

    def get_executions(
        self,
        function_id: UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> list[FunctionExecution]:
        """Get execution history for a function."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT fe.id, fe.function_id, fe.executed_by, fe.parameters,
                       fe.result_type, fe.result_preview, fe.row_count,
                       fe.execution_time_ms, fe.error_message, fe.executed_at,
                       u.display_name as executed_by_name
                FROM function_executions fe
                LEFT JOIN public.users u ON u.id = fe.executed_by
                WHERE fe.function_id = %s
                ORDER BY fe.executed_at DESC
                LIMIT %s OFFSET %s
                """,
                (str(function_id), limit, offset),
            )
            rows = cursor.fetchall()

            return [
                FunctionExecution(
                    id=row["id"],
                    function_id=row["function_id"],
                    executed_by=row["executed_by"],
                    executed_by_name=row["executed_by_name"],
                    parameters=json.loads(row["parameters"]) if row["parameters"] else None,
                    result_type=row["result_type"],
                    result_preview=row["result_preview"],
                    row_count=row["row_count"],
                    execution_time_ms=row["execution_time_ms"],
                    error_message=row["error_message"],
                    executed_at=row["executed_at"],
                )
                for row in rows
            ]

    # =========================================================================
    # Helper Methods
    # =========================================================================

    def _can_view_function(
        self,
        cursor: RealDictCursor,
        user_id: UUID,
        func_row: dict,
    ) -> bool:
        """Check if user can view a function."""
        # Owner can always view
        if str(func_row["owner_id"]) == str(user_id):
            return True

        visibility = func_row["visibility"]

        if visibility == "public":
            return True
        elif visibility == "group":
            cursor.execute(
                """
                SELECT 1 FROM function_group_access fga
                JOIN user_groups ug ON ug.group_id = fga.group_id
                WHERE fga.function_id = %s AND ug.user_id = %s
                LIMIT 1
                """,
                (str(func_row["id"]), str(user_id)),
            )
            return cursor.fetchone() is not None
        else:
            return False

    def _get_user_name(
        self,
        cursor: RealDictCursor,
        user_id: UUID,
    ) -> Optional[str]:
        """Get user display name."""
        cursor.execute(
            "SELECT display_name FROM public.users WHERE id = %s",
            (str(user_id),),
        )
        row = cursor.fetchone()
        return row["display_name"] if row else None

    def _get_group_access(
        self,
        cursor: RealDictCursor,
        function_id: UUID,
    ) -> list[FunctionGroupAccess]:
        """Get groups with access to a function."""
        cursor.execute(
            """
            SELECT fga.group_id, g.name as group_name, fga.granted_at, fga.granted_by
            FROM function_group_access fga
            JOIN groups g ON g.id = fga.group_id
            WHERE fga.function_id = %s
            ORDER BY g.name
            """,
            (str(function_id),),
        )
        return [
            FunctionGroupAccess(
                group_id=row["group_id"],
                group_name=row["group_name"],
                granted_at=row["granted_at"],
                granted_by=row["granted_by"],
            )
            for row in cursor.fetchall()
        ]

    def _set_group_access(
        self,
        cursor: RealDictCursor,
        function_id: UUID,
        group_ids: list[UUID],
        granted_by: UUID,
    ) -> list[FunctionGroupAccess]:
        """Set group access for a function (replaces existing)."""
        # Remove existing access
        cursor.execute(
            "DELETE FROM function_group_access WHERE function_id = %s",
            (str(function_id),),
        )

        # Add new access
        for group_id in group_ids:
            cursor.execute(
                """
                INSERT INTO function_group_access (function_id, group_id, granted_by)
                VALUES (%s, %s, %s)
                ON CONFLICT DO NOTHING
                """,
                (str(function_id), str(group_id), str(granted_by)),
            )

        return self._get_group_access(cursor, function_id)

    def _save_version(
        self,
        cursor: RealDictCursor,
        function_id: UUID,
        version: int,
        code: str,
        parameters: str | None,
        change_type: ChangeType,
        changed_by: UUID,
        change_reason: Optional[str] = None,
    ) -> None:
        """Save a function version to history."""
        cursor.execute(
            """
            INSERT INTO function_versions
                (function_id, version, code, parameters, change_type, changed_by, change_reason)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (function_id, version) DO UPDATE
            SET code = EXCLUDED.code, parameters = EXCLUDED.parameters,
                change_type = EXCLUDED.change_type, changed_by = EXCLUDED.changed_by,
                change_reason = EXCLUDED.change_reason
            """,
            (
                str(function_id),
                version,
                code,
                parameters,
                change_type.value,
                str(changed_by),
                change_reason,
            ),
        )

    def _parse_parameters(self, params_json: str | list | None) -> list[FunctionParameter]:
        """Parse parameters from JSON storage format."""
        if params_json is None:
            return []
        if isinstance(params_json, list):
            params_list = params_json
        else:
            try:
                params_list = json.loads(params_json)
            except (json.JSONDecodeError, TypeError):
                return []

        return [FunctionParameter(**p) for p in params_list]

    # =========================================================================
    # Health Check
    # =========================================================================

    def health_check(self) -> bool:
        """Check if database is accessible."""
        try:
            with self._get_cursor() as cursor:
                cursor.execute("SELECT 1")
                return True
        except Exception:
            return False
