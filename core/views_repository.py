"""Repository for Views module database operations.

Apache Iceberg Views provide a way to save and share SQL queries as named,
reusable objects within the catalog hierarchy.
"""

import logging
from typing import Any, Optional
from uuid import UUID


from psycopg2.extras import Json, RealDictCursor

from core.base_repository import BaseRepository
from models.views import (
    ChangeType,
    View,
    ViewCreate,
    ViewField,
    ViewGroupAccess,
    ViewListFilters,
    ViewListResponse,
    ViewSummary,
    ViewTag,
    ViewUpdate,
    ViewVersionDetail,
    ViewVersionHistory,
    ViewVisibility,
    TagSuggestion,
)

logger = logging.getLogger(__name__)


# ============================================================================
# Schema Inference
# ============================================================================


def infer_view_schema(sql: str) -> list[ViewField]:
    """
    Infer schema from SQL query using DuckDB DESCRIBE.

    Args:
        sql: SQL query string

    Returns:
        List of ViewField objects representing the output schema
    """
    import duckdb
    from core.catalog import Catalog
    from config.settings import get_duckdb_config

    duckdb_config = get_duckdb_config()
    con = duckdb.connect()

    try:
        # Configure DuckDB
        con.execute(f"SET memory_limit='{duckdb_config.memory_limit}'")
        if duckdb_config.threads > 0:
            con.execute(f"SET threads={duckdb_config.threads}")

        # Check if SQL references tables (has FROM/JOIN/INTO keywords)
        sql_upper = sql.upper()
        has_table_refs = any(kw in sql_upper for kw in ['FROM ', 'JOIN ', 'INTO ', 'UPDATE ', 'TABLE '])

        if has_table_refs:
            # We need to load referenced tables to infer schema
            # Use the catalog to get table data
            try:
                from core.query import _extract_table_references

                catalog = Catalog()
                available_tables: set[str] = set()
                for namespace in catalog.list_namespaces():
                    for table_name in catalog.list_tables(namespace):
                        available_tables.add(f"{namespace}.{table_name}".lower())

                referenced_tables = _extract_table_references(sql, available_tables)

                created_databases: set[str] = set()
                created_schemas: set[str] = set()

                for full_table_name in referenced_tables:
                    parts = full_table_name.split(".")
                    if len(parts) != 3:
                        continue

                    db_name, schema_name, table_name = parts

                    if db_name not in created_databases:
                        con.execute(f"ATTACH ':memory:' AS \"{db_name}\"")
                        created_databases.add(db_name)

                    schema_key = f"{db_name}.{schema_name}"
                    if schema_key not in created_schemas:
                        con.execute(f"CREATE SCHEMA IF NOT EXISTS \"{db_name}\".\"{schema_name}\"")
                        created_schemas.add(schema_key)

                    iceberg_table = catalog.get_table(full_table_name)
                    arrow_table = iceberg_table.scan().to_arrow()

                    temp_name = f"_temp_{db_name}_{schema_name}_{table_name}"
                    con.register(temp_name, arrow_table)
                    con.execute(
                        f"CREATE TABLE \"{db_name}\".\"{schema_name}\".\"{table_name}\" "
                        f"AS SELECT * FROM {temp_name}"
                    )
                    con.execute(f"DROP VIEW {temp_name}")

            except Exception as e:
                logger.warning(f"Error loading tables for schema inference: {e}")
                # Continue with DESCRIBE anyway - might fail but let's try

        # CAT-215: binding the caller's SQL must not reach files or the network
        # (read_csv binds by sampling the file), so sandbox before DESCRIBE.
        from core.sql_guard import lock_down, require_single_statement

        require_single_statement(sql)
        lock_down(con)

        # Use DESCRIBE to get schema
        describe_sql = f"DESCRIBE ({sql})"
        result = con.execute(describe_sql).fetchall()

        schema = []
        for i, row in enumerate(result):
            # DuckDB DESCRIBE returns: column_name, column_type, null, key, default, extra
            col_name = row[0]
            col_type = row[1]
            is_nullable = row[2] == "YES" if len(row) > 2 else True

            schema.append(ViewField(
                id=i + 1,
                name=col_name,
                type=_map_duckdb_type(col_type),
                required=not is_nullable,
                doc=None
            ))

        return schema

    except Exception as e:
        logger.error(f"Failed to infer schema: {e}")
        # Return empty schema on failure - view can still be created
        return []
    finally:
        con.close()


def _map_duckdb_type(duckdb_type: str) -> str:
    """Map DuckDB types to Iceberg types."""
    type_mapping = {
        "VARCHAR": "string",
        "CHAR": "string",
        "TEXT": "string",
        "INTEGER": "int",
        "INT": "int",
        "INT4": "int",
        "BIGINT": "long",
        "INT8": "long",
        "SMALLINT": "int",
        "INT2": "int",
        "TINYINT": "int",
        "DOUBLE": "double",
        "FLOAT8": "double",
        "FLOAT": "float",
        "FLOAT4": "float",
        "REAL": "float",
        "BOOLEAN": "boolean",
        "BOOL": "boolean",
        "DATE": "date",
        "TIMESTAMP": "timestamp",
        "TIMESTAMPTZ": "timestamptz",
        "TIMESTAMP WITH TIME ZONE": "timestamptz",
        "TIME": "time",
        "DECIMAL": "decimal",
        "NUMERIC": "decimal",
        "HUGEINT": "long",
        "UBIGINT": "long",
        "UINTEGER": "int",
        "UUID": "uuid",
        "BLOB": "binary",
        "BYTEA": "binary",
    }
    # Handle parameterized types like VARCHAR(255), DECIMAL(10,2)
    base_type = duckdb_type.split("(")[0].upper().strip()
    return type_mapping.get(base_type, "string")


# ============================================================================
# Repository
# ============================================================================


class ViewsRepository(BaseRepository):
    """Repository for View CRUD operations."""

    def __init__(self, connection_string: str = None):
        """Initialize the repository.

        Note: Views are stored in the Iceberg Catalog DB (port 5432),
        not the Supabase App DB (port 5433).
        """
        super().__init__(connection_string, pool_type="catalog_db")

    # =========================================================================
    # View CRUD
    # =========================================================================

    def create_view(
        self,
        view: ViewCreate,
        owner_id: UUID,
        schema: Optional[list[ViewField]] = None,
    ) -> View:
        """Create a new view with initial version."""
        with self._get_cursor() as cursor:
            # Infer schema if not provided
            if schema is None:
                try:
                    schema = infer_view_schema(view.sql)
                except Exception as e:
                    logger.warning(f"Schema inference failed: {e}")
                    schema = []

            # Create the view
            cursor.execute(
                """
                INSERT INTO views (name, catalog, namespace, description, owner_id, visibility)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id, view_uuid, name, catalog, namespace, description, owner_id,
                          visibility, current_version_id, star_count, execution_count,
                          created_at, updated_at
                """,
                (
                    view.name,
                    view.catalog,
                    view.namespace,
                    view.description,
                    str(owner_id),
                    view.visibility.value,
                ),
            )
            view_row = cursor.fetchone()
            view_id = view_row["id"]

            # Save schema
            schema_json = {
                "schema_id": 1,
                "type": "struct",
                "fields": [f.model_dump() for f in schema]
            }
            cursor.execute(
                """
                INSERT INTO view_schemas (view_id, schema_id, schema_json)
                VALUES (%s, %s, %s)
                """,
                (str(view_id), 1, Json(schema_json)),
            )

            # Save initial version
            self._save_version(
                cursor,
                view_id,
                1,  # version_id
                1,  # schema_id
                view.sql,
                view.catalog,
                view.namespace,
                ChangeType.CREATE,
                owner_id,
            )

            # Log version change
            cursor.execute(
                """
                INSERT INTO view_version_log (view_id, version_id, changed_by)
                VALUES (%s, %s, %s)
                """,
                (str(view_id), 1, str(owner_id)),
            )

            # Create or get tags and associate them
            tags = self._create_and_associate_tags(cursor, view_id, view.tags)

            # Add group access if visibility is group
            groups = []
            if view.visibility == ViewVisibility.GROUP and view.group_ids:
                groups = self._set_group_access(cursor, view_id, view.group_ids, owner_id)

            # Get owner info
            owner_name = self._get_user_name(cursor, owner_id)

            return View(
                id=view_row["id"],
                view_uuid=view_row["view_uuid"],
                name=view_row["name"],
                catalog=view_row["catalog"],
                namespace=view_row["namespace"],
                identifier=f"{view_row['catalog']}.{view_row['namespace']}.{view_row['name']}",
                sql=view.sql,
                description=view_row["description"],
                schema_=schema,
                version=view_row["current_version_id"],
                owner_id=view_row["owner_id"],
                owner_name=owner_name,
                visibility=ViewVisibility(view_row["visibility"]),
                groups=groups,
                is_starred=False,
                star_count=view_row["star_count"],
                execution_count=view_row["execution_count"],
                tags=tags,
                created_at=view_row["created_at"],
                updated_at=view_row["updated_at"],
            )

    def get_view(
        self,
        view_id: UUID,
        user_id: Optional[UUID] = None,
    ) -> Optional[View]:
        """Get a view by ID with visibility check."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT v.id, v.view_uuid, v.name, v.catalog, v.namespace, v.description,
                       v.owner_id, v.visibility, v.current_version_id, v.current_schema_id,
                       v.star_count, v.execution_count, v.created_at, v.updated_at
                FROM views v
                WHERE v.id = %s
                """,
                (str(view_id),),
            )
            view_row = cursor.fetchone()
            if not view_row:
                return None

            # Check visibility
            if user_id and not self._can_view(cursor, user_id, view_row):
                return None

            # Get current SQL from version
            cursor.execute(
                """
                SELECT sql_text FROM view_versions
                WHERE view_id = %s AND version_id = %s
                """,
                (str(view_id), view_row["current_version_id"]),
            )
            version_row = cursor.fetchone()
            sql_text = version_row["sql_text"] if version_row else ""

            # Get schema
            cursor.execute(
                """
                SELECT schema_json FROM view_schemas
                WHERE view_id = %s AND schema_id = %s
                """,
                (str(view_id), view_row["current_schema_id"]),
            )
            schema_row = cursor.fetchone()
            schema = []
            if schema_row and schema_row["schema_json"]:
                schema_json = schema_row["schema_json"]
                schema = [ViewField(**f) for f in schema_json.get("fields", [])]

            # Get tags
            tags = self._get_view_tags(cursor, view_id)

            # Get group access
            groups = self._get_group_access(cursor, view_id)

            # Check if starred by user
            is_starred = False
            if user_id:
                cursor.execute(
                    "SELECT 1 FROM view_stars WHERE user_id = %s AND view_id = %s",
                    (str(user_id), str(view_id)),
                )
                is_starred = cursor.fetchone() is not None

            return View(
                id=view_row["id"],
                view_uuid=view_row["view_uuid"],
                name=view_row["name"],
                catalog=view_row["catalog"],
                namespace=view_row["namespace"],
                identifier=f"{view_row['catalog']}.{view_row['namespace']}.{view_row['name']}",
                sql=sql_text,
                description=view_row["description"],
                schema_=schema,
                version=view_row["current_version_id"],
                owner_id=view_row["owner_id"],
                owner_name=None,  # User names are in Supabase App DB, not resolved here
                visibility=ViewVisibility(view_row["visibility"]),
                groups=groups,
                is_starred=is_starred,
                star_count=view_row["star_count"],
                execution_count=view_row["execution_count"],
                tags=tags,
                created_at=view_row["created_at"],
                updated_at=view_row["updated_at"],
            )

    def get_view_by_identifier(
        self,
        catalog: str,
        namespace: str,
        name: str,
        user_id: Optional[UUID] = None,
    ) -> Optional[View]:
        """Get view by catalog.namespace.name identifier."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id FROM views
                WHERE catalog = %s AND namespace = %s AND name = %s
                """,
                (catalog, namespace, name),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return self.get_view(row["id"], user_id)

    def update_view(
        self,
        view_id: UUID,
        update: ViewUpdate,
        user_id: UUID,
    ) -> Optional[View]:
        """Update a view, creating a new version if SQL changed."""
        with self._get_cursor() as cursor:
            # Get current view and verify ownership
            cursor.execute(
                """
                SELECT id, owner_id, current_version_id, current_schema_id, visibility,
                       catalog, namespace, description
                FROM views WHERE id = %s
                """,
                (str(view_id),),
            )
            current = cursor.fetchone()
            if not current:
                return None
            if str(current["owner_id"]) != str(user_id):
                return None

            # Get current SQL
            cursor.execute(
                """
                SELECT sql_text FROM view_versions
                WHERE view_id = %s AND version_id = %s
                """,
                (str(view_id), current["current_version_id"]),
            )
            current_version = cursor.fetchone()
            current_sql = current_version["sql_text"] if current_version else ""

            # Determine new values
            new_sql = update.sql if update.sql is not None else current_sql
            new_description = update.description if update.description is not None else current["description"]
            new_visibility = update.visibility.value if update.visibility is not None else current["visibility"]

            # Check if SQL changed
            sql_changed = update.sql is not None and update.sql != current_sql

            new_version_id = current["current_version_id"]
            new_schema_id = current["current_schema_id"]

            if sql_changed:
                # Increment version
                new_version_id = current["current_version_id"] + 1

                # Infer new schema
                try:
                    new_schema = infer_view_schema(new_sql)
                    # Check if schema changed
                    cursor.execute(
                        """
                        SELECT schema_json FROM view_schemas
                        WHERE view_id = %s AND schema_id = %s
                        """,
                        (str(view_id), current["current_schema_id"]),
                    )
                    old_schema_row = cursor.fetchone()
                    old_schema_fields = old_schema_row["schema_json"].get("fields", []) if old_schema_row else []

                    # Simple comparison - if field count or names changed, new schema
                    new_schema_fields = [f.model_dump() for f in new_schema]
                    schema_changed = (
                        len(new_schema_fields) != len(old_schema_fields) or
                        [f["name"] for f in new_schema_fields] != [f["name"] for f in old_schema_fields]
                    )

                    if schema_changed:
                        new_schema_id = current["current_schema_id"] + 1
                        schema_json = {
                            "schema_id": new_schema_id,
                            "type": "struct",
                            "fields": new_schema_fields
                        }
                        cursor.execute(
                            """
                            INSERT INTO view_schemas (view_id, schema_id, schema_json)
                            VALUES (%s, %s, %s)
                            """,
                            (str(view_id), new_schema_id, Json(schema_json)),
                        )
                except Exception as e:
                    logger.warning(f"Schema inference failed during update: {e}")

                # Save new version
                self._save_version(
                    cursor,
                    view_id,
                    new_version_id,
                    new_schema_id,
                    new_sql,
                    current["catalog"],
                    current["namespace"],
                    ChangeType.UPDATE,
                    user_id,
                    update.change_reason,
                )

                # Log version change
                cursor.execute(
                    """
                    INSERT INTO view_version_log (view_id, version_id, changed_by)
                    VALUES (%s, %s, %s)
                    """,
                    (str(view_id), new_version_id, str(user_id)),
                )

            # Update view record
            cursor.execute(
                """
                UPDATE views
                SET description = %s, visibility = %s, current_version_id = %s,
                    current_schema_id = %s
                WHERE id = %s
                """,
                (new_description, new_visibility, new_version_id, new_schema_id, str(view_id)),
            )

            # Update tags if provided
            if update.tags is not None:
                cursor.execute(
                    "DELETE FROM view_tag_associations WHERE view_id = %s",
                    (str(view_id),),
                )
                self._create_and_associate_tags(cursor, view_id, update.tags)

            # Update group access if provided
            if update.group_ids is not None:
                self._set_group_access(cursor, view_id, update.group_ids, user_id)

            return self.get_view(view_id, user_id)

    def delete_view(self, view_id: UUID, user_id: UUID) -> bool:
        """Delete a view (owner only)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM views WHERE id = %s AND owner_id = %s RETURNING id",
                (str(view_id), str(user_id)),
            )
            return cursor.fetchone() is not None

    def list_views(
        self,
        filters: ViewListFilters,
        user_id: UUID,
    ) -> ViewListResponse:
        """List views with filters."""
        with self._get_cursor() as cursor:
            conditions = []
            params: list[Any] = []

            # Scope filtering
            if filters.scope == "my":
                conditions.append("v.owner_id = %s")
                params.append(str(user_id))
            elif filters.scope == "starred":
                conditions.append(
                    "EXISTS (SELECT 1 FROM view_stars vs WHERE vs.view_id = v.id AND vs.user_id = %s)"
                )
                params.append(str(user_id))
            elif filters.scope == "public":
                conditions.append("v.visibility = 'public'")
            else:
                # "all" - show views user can access
                # Note: For group visibility, we show views that have groups configured.
                # Full group membership verification requires the App DB (user_groups table).
                # Currently simplified to show all group-shared views.
                conditions.append("""
                    (v.owner_id = %s OR v.visibility = 'public' OR
                     (v.visibility = 'group' AND EXISTS (
                         SELECT 1 FROM view_group_access vga
                         WHERE vga.view_id = v.id
                     )))
                """)
                params.append(str(user_id))

            # Catalog/namespace filters
            if filters.catalog:
                conditions.append("v.catalog = %s")
                params.append(filters.catalog)

            if filters.namespace:
                conditions.append("v.namespace = %s")
                params.append(filters.namespace)

            # Visibility filter
            if filters.visibility:
                conditions.append("v.visibility = %s")
                params.append(filters.visibility.value)

            # Owner filter
            if filters.owner_id:
                conditions.append("v.owner_id = %s")
                params.append(str(filters.owner_id))

            # Tag filtering
            if filters.tags:
                conditions.append("""
                    EXISTS (
                        SELECT 1 FROM view_tag_associations vta
                        JOIN view_tags vt ON vt.id = vta.tag_id
                        WHERE vta.view_id = v.id AND vt.name = ANY(%s)
                    )
                """)
                params.append(filters.tags)

            # Search filtering
            if filters.search:
                conditions.append("""
                    to_tsvector('english', coalesce(v.name, '') || ' ' || coalesce(v.description, ''))
                    @@ plainto_tsquery('english', %s)
                """)
                params.append(filters.search)

            # Starred only filter
            if filters.starred_only:
                conditions.append(
                    "EXISTS (SELECT 1 FROM view_stars vs WHERE vs.view_id = v.id AND vs.user_id = %s)"
                )
                params.append(str(user_id))

            where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

            # Sorting
            sort_column = {
                "updated": "v.updated_at",
                "created": "v.created_at",
                "name": "v.name",
                "stars": "v.star_count",
                "executions": "v.execution_count",
            }.get(filters.sort_by, "v.updated_at")
            sort_order = "DESC" if filters.sort_order == "desc" else "ASC"

            # Get total count
            cursor.execute(
                f"SELECT COUNT(*) FROM views v {where_clause}",
                params,
            )
            total = cursor.fetchone()["count"]

            # Get paginated results
            offset = (filters.page - 1) * filters.limit
            query_params = params + [filters.limit, offset]

            cursor.execute(
                f"""
                SELECT v.id, v.view_uuid, v.name, v.catalog, v.namespace, v.description,
                       v.owner_id, v.visibility, v.current_version_id, v.star_count,
                       v.execution_count, v.created_at, v.updated_at,
                       EXISTS (SELECT 1 FROM view_stars vs WHERE vs.view_id = v.id AND vs.user_id = %s) as is_starred
                FROM views v
                {where_clause}
                ORDER BY {sort_column} {sort_order}
                LIMIT %s OFFSET %s
                """,
                [str(user_id)] + query_params,
            )
            rows = cursor.fetchall()

            views = []
            for row in rows:
                tags = self._get_view_tags(cursor, row["id"])
                views.append(
                    ViewSummary(
                        id=row["id"],
                        view_uuid=row["view_uuid"],
                        name=row["name"],
                        catalog=row["catalog"],
                        namespace=row["namespace"],
                        identifier=f"{row['catalog']}.{row['namespace']}.{row['name']}",
                        description=row["description"],
                        owner_id=row["owner_id"],
                        owner_name=None,  # User names are in Supabase App DB
                        visibility=ViewVisibility(row["visibility"]),
                        is_starred=row["is_starred"],
                        star_count=row["star_count"],
                        execution_count=row["execution_count"],
                        version=row["current_version_id"],
                        tags=tags,
                        created_at=row["created_at"],
                        updated_at=row["updated_at"],
                    )
                )

            return ViewListResponse(
                views=views,
                total=total,
                page=filters.page,
                limit=filters.limit,
                has_more=(filters.page * filters.limit) < total,
            )

    def list_views_in_namespace(
        self,
        catalog: str,
        namespace: str,
        user_id: UUID,
    ) -> list[ViewSummary]:
        """List views in a specific namespace."""
        filters = ViewListFilters(
            catalog=catalog,
            namespace=namespace,
            scope="all",
            limit=100,
        )
        result = self.list_views(filters, user_id)
        return result.views

    def rename_view(
        self,
        catalog: str,
        namespace: str,
        name: str,
        new_catalog: str,
        new_namespace: str,
        new_name: str,
    ) -> bool:
        """Rename a view (move to new catalog/namespace/name).

        Args:
            catalog: Current catalog name
            namespace: Current namespace name
            name: Current view name
            new_catalog: Target catalog name
            new_namespace: Target namespace name
            new_name: Target view name

        Returns:
            True if renamed successfully, False if source not found or target exists
        """
        with self._get_cursor() as cursor:
            # Check source exists
            cursor.execute(
                "SELECT id FROM views WHERE catalog = %s AND namespace = %s AND name = %s",
                (catalog, namespace, name),
            )
            source = cursor.fetchone()
            if not source:
                return False

            # Check target doesn't exist
            cursor.execute(
                "SELECT id FROM views WHERE catalog = %s AND namespace = %s AND name = %s",
                (new_catalog, new_namespace, new_name),
            )
            if cursor.fetchone():
                return False

            # Rename
            cursor.execute(
                """
                UPDATE views
                SET catalog = %s, namespace = %s, name = %s
                WHERE id = %s
                """,
                (new_catalog, new_namespace, new_name, str(source["id"])),
            )
            return True

    # =========================================================================
    # Version History
    # =========================================================================

    def get_version_history(
        self,
        view_id: UUID,
        limit: int = 50,
    ) -> ViewVersionHistory:
        """Get version history for a view."""
        with self._get_cursor() as cursor:
            # Get current version
            cursor.execute(
                "SELECT current_version_id FROM views WHERE id = %s",
                (str(view_id),),
            )
            view_row = cursor.fetchone()
            current_version = view_row["current_version_id"] if view_row else 1

            # Get versions
            cursor.execute(
                """
                SELECT vv.version_id, vv.sql_text, vv.schema_id, vv.change_type,
                       vv.created_by, vv.created_at, vv.change_reason
                FROM view_versions vv
                WHERE vv.view_id = %s
                ORDER BY vv.version_id DESC
                LIMIT %s
                """,
                (str(view_id), limit),
            )
            rows = cursor.fetchall()

            versions = [
                ViewVersionDetail(
                    version_id=row["version_id"],
                    sql=row["sql_text"],
                    schema_id=row["schema_id"],
                    change_type=ChangeType(row["change_type"]),
                    created_by=row["created_by"],
                    created_by_name=None,  # User names are in Supabase App DB
                    created_at=row["created_at"],
                    change_reason=row["change_reason"],
                )
                for row in rows
            ]

            return ViewVersionHistory(
                view_id=view_id,
                current_version=current_version,
                versions=versions,
            )

    def restore_version(
        self,
        view_id: UUID,
        version_id: int,
        user_id: UUID,
        reason: Optional[str] = None,
    ) -> Optional[View]:
        """Restore view to a previous version (creates new version)."""
        with self._get_cursor() as cursor:
            # Verify ownership
            cursor.execute(
                "SELECT owner_id, current_version_id, catalog, namespace FROM views WHERE id = %s",
                (str(view_id),),
            )
            view = cursor.fetchone()
            if not view or str(view["owner_id"]) != str(user_id):
                return None

            # Get target version
            cursor.execute(
                """
                SELECT sql_text, schema_id FROM view_versions
                WHERE view_id = %s AND version_id = %s
                """,
                (str(view_id), version_id),
            )
            target = cursor.fetchone()
            if not target:
                return None

            # Create new version with old SQL
            new_version_id = view["current_version_id"] + 1

            self._save_version(
                cursor,
                view_id,
                new_version_id,
                target["schema_id"],
                target["sql_text"],
                view["catalog"],
                view["namespace"],
                ChangeType.RESTORE,
                user_id,
                reason or f"Restored to version {version_id}",
            )

            # Update view
            cursor.execute(
                """
                UPDATE views
                SET current_version_id = %s, current_schema_id = %s
                WHERE id = %s
                """,
                (new_version_id, target["schema_id"], str(view_id)),
            )

            # Log version change
            cursor.execute(
                """
                INSERT INTO view_version_log (view_id, version_id, changed_by)
                VALUES (%s, %s, %s)
                """,
                (str(view_id), new_version_id, str(user_id)),
            )

            return self.get_view(view_id, user_id)

    # =========================================================================
    # Star Operations
    # =========================================================================

    def star_view(self, view_id: UUID, user_id: UUID) -> bool:
        """Star a view."""
        with self._get_cursor() as cursor:
            try:
                cursor.execute(
                    """
                    INSERT INTO view_stars (user_id, view_id)
                    VALUES (%s, %s)
                    ON CONFLICT DO NOTHING
                    """,
                    (str(user_id), str(view_id)),
                )
                # Update star count
                cursor.execute(
                    "UPDATE views SET star_count = star_count + 1 WHERE id = %s",
                    (str(view_id),),
                )
                return True
            except Exception:
                return False

    def unstar_view(self, view_id: UUID, user_id: UUID) -> bool:
        """Unstar a view."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM view_stars WHERE user_id = %s AND view_id = %s RETURNING user_id",
                (str(user_id), str(view_id)),
            )
            if cursor.fetchone() is not None:
                # Update star count
                cursor.execute(
                    "UPDATE views SET star_count = GREATEST(0, star_count - 1) WHERE id = %s",
                    (str(view_id),),
                )
                return True
            return False

    # =========================================================================
    # Execution
    # =========================================================================

    def execute_view(
        self,
        view_id: UUID,
        user_id: UUID,
        limit: int = 1000,
    ) -> dict[str, Any]:
        """Execute view SQL and return results."""
        view = self.get_view(view_id, user_id)
        if not view:
            raise ValueError("View not found or access denied")

        # Execute SQL
        from core.catalog import Catalog
        from core.query import query_sql, sanitize_for_json

        catalog = Catalog()

        # Add LIMIT to SQL if not present
        sql = view.sql
        if "LIMIT" not in sql.upper():
            sql = f"{sql.rstrip().rstrip(';')} LIMIT {limit}"

        arrow_table = query_sql(catalog, sql)

        # Convert to columnar format
        data = {col: arrow_table.column(col).to_pylist() for col in arrow_table.column_names}
        data = sanitize_for_json(data)

        # Build schema
        schema = []
        for field in arrow_table.schema:
            schema.append({
                "name": field.name,
                "type": str(field.type),
            })

        # Increment execution count
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE views SET execution_count = execution_count + 1 WHERE id = %s",
                (str(view_id),),
            )

        return {
            "schema": schema,
            "data": data,
            "row_count": arrow_table.num_rows,
            "truncated": arrow_table.num_rows >= limit,
        }

    def get_view_schema(self, view_id: UUID, user_id: UUID) -> list[ViewField]:
        """Get the current schema of a view."""
        view = self.get_view(view_id, user_id)
        if not view:
            return []
        return view.schema_

    # =========================================================================
    # Tag Operations
    # =========================================================================

    def get_tag_suggestions(
        self,
        prefix: str,
        limit: int = 10,
    ) -> list[TagSuggestion]:
        """Get tag suggestions based on prefix."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT name, usage_count
                FROM view_tags
                WHERE name LIKE %s
                ORDER BY usage_count DESC, name
                LIMIT %s
                """,
                (f"{prefix.lower()}%", limit),
            )
            return [
                TagSuggestion(name=row["name"], usage_count=row["usage_count"])
                for row in cursor.fetchall()
            ]

    def get_popular_tags(self, limit: int = 20) -> list[TagSuggestion]:
        """Get most popular tags."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT name, usage_count
                FROM view_tags
                WHERE usage_count > 0
                ORDER BY usage_count DESC, name
                LIMIT %s
                """,
                (limit,),
            )
            return [
                TagSuggestion(name=row["name"], usage_count=row["usage_count"])
                for row in cursor.fetchall()
            ]

    # =========================================================================
    # Helper Methods
    # =========================================================================

    def _can_view(
        self,
        cursor: RealDictCursor,
        user_id: UUID,
        view_row: dict,
    ) -> bool:
        """Check if user can view a view.

        Note: Group membership checks are simplified since user_groups
        is in Supabase App DB. For 'group' visibility, we check if ANY
        groups have access. Full membership verification should be done
        at the API layer if needed.
        """
        # Owner can always view
        if str(view_row["owner_id"]) == str(user_id):
            return True

        visibility = view_row["visibility"]

        if visibility == "public":
            return True
        elif visibility == "group":
            # Check if view has any group access configured
            # Note: We can't verify user's group membership here since
            # user_groups table is in Supabase. Return True if groups
            # are configured - caller should verify membership if strict
            # access control is needed.
            cursor.execute(
                """
                SELECT 1 FROM view_group_access vga
                WHERE vga.view_id = %s
                LIMIT 1
                """,
                (str(view_row["id"]),),
            )
            return cursor.fetchone() is not None
        else:
            return False

    def _get_user_name(
        self,
        cursor: RealDictCursor,
        user_id: UUID,
    ) -> Optional[str]:
        """Get user display name.

        Note: User names are stored in Supabase App DB, not in Catalog DB.
        This method returns None. User name resolution should be done at
        the API layer if needed.
        """
        return None

    def _get_view_tags(
        self,
        cursor: RealDictCursor,
        view_id: UUID,
    ) -> list[ViewTag]:
        """Get tags for a view."""
        cursor.execute(
            """
            SELECT vt.id, vt.name, vt.usage_count
            FROM view_tags vt
            JOIN view_tag_associations vta ON vta.tag_id = vt.id
            WHERE vta.view_id = %s
            ORDER BY vt.name
            """,
            (str(view_id),),
        )
        return [
            ViewTag(id=row["id"], name=row["name"], usage_count=row["usage_count"])
            for row in cursor.fetchall()
        ]

    def _get_group_access(
        self,
        cursor: RealDictCursor,
        view_id: UUID,
    ) -> list[ViewGroupAccess]:
        """Get groups with access to a view.

        Note: Group names are stored in Supabase App DB, not in Catalog DB.
        group_name will be None. Name resolution should be done at the API
        layer if needed.
        """
        cursor.execute(
            """
            SELECT vga.group_id, vga.granted_at, vga.granted_by
            FROM view_group_access vga
            WHERE vga.view_id = %s
            ORDER BY vga.group_id
            """,
            (str(view_id),),
        )
        return [
            ViewGroupAccess(
                group_id=row["group_id"],
                group_name=None,  # Group names are in Supabase App DB
                granted_at=row["granted_at"],
                granted_by=row["granted_by"],
            )
            for row in cursor.fetchall()
        ]

    def _create_and_associate_tags(
        self,
        cursor: RealDictCursor,
        view_id: UUID,
        tag_names: list[str],
    ) -> list[ViewTag]:
        """Create tags if needed and associate them with a view."""
        tags = []
        for name in tag_names:
            name = name.lower().strip()
            if not name:
                continue

            # Insert or get tag
            cursor.execute(
                """
                INSERT INTO view_tags (name)
                VALUES (%s)
                ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name
                RETURNING id, name, usage_count
                """,
                (name,),
            )
            tag_row = cursor.fetchone()

            # Create association
            cursor.execute(
                """
                INSERT INTO view_tag_associations (view_id, tag_id)
                VALUES (%s, %s)
                ON CONFLICT DO NOTHING
                """,
                (str(view_id), str(tag_row["id"])),
            )

            tags.append(
                ViewTag(
                    id=tag_row["id"],
                    name=tag_row["name"],
                    usage_count=tag_row["usage_count"],
                )
            )

        return tags

    def _set_group_access(
        self,
        cursor: RealDictCursor,
        view_id: UUID,
        group_ids: list[UUID],
        granted_by: UUID,
    ) -> list[ViewGroupAccess]:
        """Set group access for a view (replaces existing)."""
        # Remove existing access
        cursor.execute(
            "DELETE FROM view_group_access WHERE view_id = %s",
            (str(view_id),),
        )

        # Add new access
        for group_id in group_ids:
            cursor.execute(
                """
                INSERT INTO view_group_access (view_id, group_id, granted_by)
                VALUES (%s, %s, %s)
                ON CONFLICT DO NOTHING
                """,
                (str(view_id), str(group_id), str(granted_by)),
            )

        return self._get_group_access(cursor, view_id)

    def _save_version(
        self,
        cursor: RealDictCursor,
        view_id: UUID,
        version_id: int,
        schema_id: int,
        sql_text: str,
        default_catalog: str,
        default_namespace: str,
        change_type: ChangeType,
        created_by: UUID,
        change_reason: Optional[str] = None,
    ) -> None:
        """Save a view version."""
        cursor.execute(
            """
            INSERT INTO view_versions (
                view_id, version_id, schema_id, sql_text, default_catalog,
                default_namespace, change_type, created_by, change_reason
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (view_id, version_id) DO UPDATE
            SET sql_text = EXCLUDED.sql_text, schema_id = EXCLUDED.schema_id,
                change_type = EXCLUDED.change_type, created_by = EXCLUDED.created_by,
                change_reason = EXCLUDED.change_reason
            """,
            (
                str(view_id),
                version_id,
                schema_id,
                sql_text,
                default_catalog,
                default_namespace,
                change_type.value,
                str(created_by),
                change_reason,
            ),
        )
