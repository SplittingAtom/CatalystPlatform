"""Repository for Dashboard Collections database operations."""

import logging
from typing import Any, Optional
from uuid import UUID

from core.base_repository import BaseRepository
from models.analytics import DashboardAccessLevel
from models.collections import (
    Collection,
    CollectionCreate,
    CollectionItem,
    CollectionPermission,
    CollectionSummary,
    CollectionTreeNode,
    CollectionUpdate,
)

logger = logging.getLogger(__name__)


class CollectionsRepository(BaseRepository):
    """Repository for dashboard collections database operations."""

    # =========================================================================
    # Collection CRUD Operations
    # =========================================================================

    def create_collection(
        self,
        collection: CollectionCreate,
        owner_id: Optional[UUID] = None,
    ) -> Collection:
        """Create a new collection."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO dashboard_collections (
                    name, description, icon, parent_id, owner_id, is_public, position
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id, name, description, icon, parent_id, owner_id,
                          is_public, position, created_at, updated_at
                """,
                (
                    collection.name,
                    collection.description,
                    collection.icon,
                    str(collection.parent_id) if collection.parent_id else None,
                    str(owner_id) if owner_id else None,
                    collection.is_public,
                    collection.position,
                ),
            )
            row = cursor.fetchone()
            return self._row_to_collection(row)

    def get_collection(self, collection_id: UUID) -> Optional[Collection]:
        """Get a collection by ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, name, description, icon, parent_id, owner_id,
                       is_public, position, created_at, updated_at
                FROM dashboard_collections
                WHERE id = %s
                """,
                (str(collection_id),),
            )
            row = cursor.fetchone()
            return self._row_to_collection(row) if row else None

    def list_collections(
        self,
        parent_id: Optional[UUID] = None,
        owner_id: Optional[UUID] = None,
        include_public: bool = True,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[CollectionSummary], int]:
        """List collections with optional filtering."""
        with self._get_cursor() as cursor:
            # Build WHERE clause
            conditions = []
            params: list[Any] = []

            if parent_id:
                conditions.append("c.parent_id = %s")
                params.append(str(parent_id))
            else:
                conditions.append("c.parent_id IS NULL")

            if owner_id:
                if include_public:
                    conditions.append("(c.owner_id = %s OR c.is_public = TRUE)")
                else:
                    conditions.append("c.owner_id = %s")
                params.append(str(owner_id))
            elif include_public:
                conditions.append("c.is_public = TRUE")

            where_clause = " AND ".join(conditions) if conditions else "TRUE"

            # Get total count
            cursor.execute(
                f"""
                SELECT COUNT(*) as total
                FROM dashboard_collections c
                WHERE {where_clause}
                """,
                params,
            )
            total = cursor.fetchone()["total"]

            # Get collections with counts
            params.extend([limit, offset])
            cursor.execute(
                f"""
                SELECT c.id, c.name, c.description, c.icon, c.parent_id,
                       c.is_public, c.position,
                       COALESCE(dc.dashboard_count, 0) as dashboard_count,
                       COALESCE(cc.child_count, 0) as child_count
                FROM dashboard_collections c
                LEFT JOIN (
                    SELECT collection_id, COUNT(*) as dashboard_count
                    FROM dashboard_collection_items
                    GROUP BY collection_id
                ) dc ON dc.collection_id = c.id
                LEFT JOIN (
                    SELECT parent_id, COUNT(*) as child_count
                    FROM dashboard_collections
                    WHERE parent_id IS NOT NULL
                    GROUP BY parent_id
                ) cc ON cc.parent_id = c.id
                WHERE {where_clause}
                ORDER BY c.position ASC, c.name ASC
                LIMIT %s OFFSET %s
                """,
                params,
            )
            collections = [self._row_to_collection_summary(row) for row in cursor.fetchall()]

            return collections, total

    def update_collection(
        self,
        collection_id: UUID,
        update: CollectionUpdate,
    ) -> Optional[Collection]:
        """Update a collection."""
        with self._get_cursor() as cursor:
            # Build SET clause dynamically
            updates = []
            params: list[Any] = []

            if update.name is not None:
                updates.append("name = %s")
                params.append(update.name)
            if update.description is not None:
                updates.append("description = %s")
                params.append(update.description)
            if update.icon is not None:
                updates.append("icon = %s")
                params.append(update.icon)
            if update.parent_id is not None:
                updates.append("parent_id = %s")
                params.append(str(update.parent_id))
            if update.is_public is not None:
                updates.append("is_public = %s")
                params.append(update.is_public)
            if update.position is not None:
                updates.append("position = %s")
                params.append(update.position)

            if not updates:
                return self.get_collection(collection_id)

            params.append(str(collection_id))
            cursor.execute(
                f"""
                UPDATE dashboard_collections
                SET {", ".join(updates)}, updated_at = NOW()
                WHERE id = %s
                RETURNING id, name, description, icon, parent_id, owner_id,
                          is_public, position, created_at, updated_at
                """,
                params,
            )
            row = cursor.fetchone()
            return self._row_to_collection(row) if row else None

    def delete_collection(self, collection_id: UUID) -> bool:
        """Delete a collection (cascades to items and children)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM dashboard_collections WHERE id = %s RETURNING id",
                (str(collection_id),),
            )
            return cursor.fetchone() is not None

    # =========================================================================
    # Collection Item Operations
    # =========================================================================

    def add_dashboard_to_collection(
        self,
        collection_id: UUID,
        dashboard_id: UUID,
        position: Optional[int] = None,
        added_by: Optional[UUID] = None,
    ) -> CollectionItem:
        """Add a dashboard to a collection."""
        with self._get_cursor() as cursor:
            # Get next position if not specified
            if position is None:
                cursor.execute(
                    """
                    SELECT COALESCE(MAX(position), -1) + 1 as next_pos
                    FROM dashboard_collection_items
                    WHERE collection_id = %s
                    """,
                    (str(collection_id),),
                )
                position = cursor.fetchone()["next_pos"]

            cursor.execute(
                """
                INSERT INTO dashboard_collection_items (
                    collection_id, dashboard_id, position, added_by
                )
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (collection_id, dashboard_id) DO UPDATE SET
                    position = EXCLUDED.position,
                    added_by = EXCLUDED.added_by
                RETURNING collection_id, dashboard_id, position, added_at, added_by
                """,
                (
                    str(collection_id),
                    str(dashboard_id),
                    position,
                    str(added_by) if added_by else None,
                ),
            )
            row = cursor.fetchone()
            return self._row_to_collection_item(row)

    def remove_dashboard_from_collection(
        self,
        collection_id: UUID,
        dashboard_id: UUID,
    ) -> bool:
        """Remove a dashboard from a collection."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                DELETE FROM dashboard_collection_items
                WHERE collection_id = %s AND dashboard_id = %s
                RETURNING collection_id
                """,
                (str(collection_id), str(dashboard_id)),
            )
            return cursor.fetchone() is not None

    def get_dashboards_in_collection(
        self,
        collection_id: UUID,
    ) -> list[dict[str, Any]]:
        """Get all dashboards in a collection with their details."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT d.id, d.name, d.description, d.owner_id, d.is_public,
                       d.is_template, d.version, d.created_at, d.updated_at,
                       ci.position,
                       (SELECT COUNT(*) FROM bi_charts WHERE dashboard_id = d.id) as chart_count
                FROM dashboard_collection_items ci
                JOIN bi_dashboards d ON d.id = ci.dashboard_id
                WHERE ci.collection_id = %s
                ORDER BY ci.position ASC, d.name ASC
                """,
                (str(collection_id),),
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_collections_for_dashboard(
        self,
        dashboard_id: UUID,
    ) -> list[Collection]:
        """Get all collections that contain a dashboard."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT c.id, c.name, c.description, c.icon, c.parent_id,
                       c.owner_id, c.is_public, c.position, c.created_at, c.updated_at
                FROM dashboard_collections c
                JOIN dashboard_collection_items ci ON ci.collection_id = c.id
                WHERE ci.dashboard_id = %s
                ORDER BY c.name ASC
                """,
                (str(dashboard_id),),
            )
            return [self._row_to_collection(row) for row in cursor.fetchall()]

    def move_dashboard(
        self,
        dashboard_id: UUID,
        source_collection_id: Optional[UUID],
        target_collection_id: Optional[UUID],
        position: Optional[int] = None,
        moved_by: Optional[UUID] = None,
    ) -> bool:
        """Move a dashboard from one collection to another."""
        with self._get_cursor() as cursor:
            # Remove from source collection if specified
            if source_collection_id:
                cursor.execute(
                    """
                    DELETE FROM dashboard_collection_items
                    WHERE collection_id = %s AND dashboard_id = %s
                    """,
                    (str(source_collection_id), str(dashboard_id)),
                )

            # Add to target collection if specified
            if target_collection_id:
                if position is None:
                    cursor.execute(
                        """
                        SELECT COALESCE(MAX(position), -1) + 1 as next_pos
                        FROM dashboard_collection_items
                        WHERE collection_id = %s
                        """,
                        (str(target_collection_id),),
                    )
                    position = cursor.fetchone()["next_pos"]

                cursor.execute(
                    """
                    INSERT INTO dashboard_collection_items (
                        collection_id, dashboard_id, position, added_by
                    )
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (collection_id, dashboard_id) DO UPDATE SET
                        position = EXCLUDED.position
                    """,
                    (
                        str(target_collection_id),
                        str(dashboard_id),
                        position,
                        str(moved_by) if moved_by else None,
                    ),
                )

            return True

    # =========================================================================
    # Collection Tree Operations
    # =========================================================================

    def get_collection_tree(
        self,
        owner_id: Optional[UUID] = None,
        include_dashboards: bool = True,
    ) -> tuple[list[CollectionTreeNode], list[dict[str, Any]]]:
        """Get hierarchical collection tree with dashboards."""
        with self._get_cursor() as cursor:
            # Build conditions for access filtering
            conditions = []
            params: list[Any] = []

            if owner_id:
                conditions.append("(c.owner_id = %s OR c.is_public = TRUE)")
                params.append(str(owner_id))
            else:
                conditions.append("c.is_public = TRUE")

            where_clause = " AND ".join(conditions) if conditions else "TRUE"

            # Get all accessible collections
            cursor.execute(
                f"""
                SELECT c.id, c.name, c.description, c.icon, c.parent_id,
                       c.is_public, c.position,
                       COALESCE(dc.dashboard_count, 0) as dashboard_count
                FROM dashboard_collections c
                LEFT JOIN (
                    SELECT collection_id, COUNT(*) as dashboard_count
                    FROM dashboard_collection_items
                    GROUP BY collection_id
                ) dc ON dc.collection_id = c.id
                WHERE {where_clause}
                ORDER BY c.position ASC, c.name ASC
                """,
                params,
            )
            all_collections = [dict(row) for row in cursor.fetchall()]

            # Get dashboards for all collections in a single query (avoid N+1)
            dashboards_by_collection: dict[str, list[dict[str, Any]]] = {}
            if include_dashboards and all_collections:
                collection_ids = [str(c["id"]) for c in all_collections]
                cursor.execute(
                    """
                    SELECT ci.collection_id, d.id, d.name, d.description, d.owner_id, d.is_public,
                           d.is_template, d.version, d.created_at, d.updated_at,
                           ci.position,
                           (SELECT COUNT(*) FROM bi_charts WHERE dashboard_id = d.id) as chart_count
                    FROM dashboard_collection_items ci
                    JOIN bi_dashboards d ON d.id = ci.dashboard_id
                    WHERE ci.collection_id = ANY(%s::uuid[])
                    ORDER BY ci.position ASC, d.name ASC
                    """,
                    (collection_ids,),
                )
                for row in cursor.fetchall():
                    coll_id = str(row["collection_id"])
                    if coll_id not in dashboards_by_collection:
                        dashboards_by_collection[coll_id] = []
                    # Convert row to dict excluding collection_id
                    dashboard_dict = {k: v for k, v in dict(row).items() if k != "collection_id"}
                    dashboards_by_collection[coll_id].append(dashboard_dict)

            # Build tree structure
            collection_map: dict[str, CollectionTreeNode] = {}
            for coll in all_collections:
                node = CollectionTreeNode(
                    id=coll["id"],
                    name=coll["name"],
                    description=coll["description"],
                    icon=coll["icon"],
                    is_public=coll["is_public"],
                    dashboard_count=coll["dashboard_count"],
                    dashboards=dashboards_by_collection.get(str(coll["id"]), []),
                )
                collection_map[str(coll["id"])] = node

            # Build parent-child relationships
            root_collections: list[CollectionTreeNode] = []
            for coll in all_collections:
                node = collection_map[str(coll["id"])]
                parent_id = coll["parent_id"]
                if parent_id and str(parent_id) in collection_map:
                    collection_map[str(parent_id)].children.append(node)
                else:
                    root_collections.append(node)

            # Get uncategorized dashboards (not in any collection)
            uncategorized: list[dict[str, Any]] = []
            if include_dashboards:
                dashboard_conditions = []
                dashboard_params: list[Any] = []

                if owner_id:
                    dashboard_conditions.append("(d.owner_id = %s OR d.is_public = TRUE)")
                    dashboard_params.append(str(owner_id))
                else:
                    dashboard_conditions.append("d.is_public = TRUE")

                dashboard_where = " AND ".join(dashboard_conditions) if dashboard_conditions else "TRUE"

                cursor.execute(
                    f"""
                    SELECT d.id, d.name, d.description, d.owner_id, d.is_public,
                           d.is_template, d.version, d.created_at, d.updated_at,
                           (SELECT COUNT(*) FROM bi_charts WHERE dashboard_id = d.id) as chart_count
                    FROM bi_dashboards d
                    WHERE NOT EXISTS (
                        SELECT 1 FROM dashboard_collection_items ci
                        WHERE ci.dashboard_id = d.id
                    )
                    AND NOT d.is_template
                    AND {dashboard_where}
                    ORDER BY d.name ASC
                    """,
                    dashboard_params,
                )
                uncategorized = [dict(row) for row in cursor.fetchall()]

            return root_collections, uncategorized

    def get_collection_ancestors(self, collection_id: UUID) -> list[dict[str, Any]]:
        """Get all ancestor collections for breadcrumb navigation."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT id, name, depth FROM get_collection_ancestors(%s)",
                (str(collection_id),),
            )
            return [dict(row) for row in cursor.fetchall()]

    # =========================================================================
    # Permission Operations
    # =========================================================================

    def get_collection_permissions(
        self,
        collection_id: UUID,
    ) -> list[CollectionPermission]:
        """Get all group permissions for a collection."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT cga.collection_id, cga.group_id, g.name as group_name,
                       cga.access_level, cga.granted_by, cga.granted_at
                FROM collection_group_access cga
                JOIN groups g ON g.id = cga.group_id
                WHERE cga.collection_id = %s
                ORDER BY g.name
                """,
                (str(collection_id),),
            )
            return [self._row_to_collection_permission(row) for row in cursor.fetchall()]

    def set_collection_permission(
        self,
        collection_id: UUID,
        group_id: UUID,
        access_level: DashboardAccessLevel,
        granted_by: Optional[UUID] = None,
    ) -> CollectionPermission:
        """Set or update a collection permission."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO collection_group_access (collection_id, group_id, access_level, granted_by)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (collection_id, group_id) DO UPDATE SET
                    access_level = EXCLUDED.access_level,
                    granted_by = EXCLUDED.granted_by,
                    granted_at = NOW()
                RETURNING collection_id, group_id, access_level, granted_by, granted_at
                """,
                (
                    str(collection_id),
                    str(group_id),
                    access_level.value,
                    str(granted_by) if granted_by else None,
                ),
            )
            row = cursor.fetchone()

            # Get group name
            cursor.execute("SELECT name FROM groups WHERE id = %s", (str(group_id),))
            group_row = cursor.fetchone()

            return CollectionPermission(
                collection_id=row["collection_id"],
                group_id=row["group_id"],
                group_name=group_row["name"] if group_row else None,
                access_level=DashboardAccessLevel(row["access_level"]),
                granted_by=row["granted_by"],
                granted_at=row["granted_at"],
            )

    def delete_collection_permission(
        self,
        collection_id: UUID,
        group_id: UUID,
    ) -> bool:
        """Remove a collection permission."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                DELETE FROM collection_group_access
                WHERE collection_id = %s AND group_id = %s
                RETURNING collection_id
                """,
                (str(collection_id), str(group_id)),
            )
            return cursor.fetchone() is not None

    def set_collection_permissions(
        self,
        collection_id: UUID,
        permissions: list[dict[str, Any]],
        granted_by: Optional[UUID] = None,
    ) -> list[CollectionPermission]:
        """Replace all collection permissions."""
        with self._get_cursor() as cursor:
            # Delete existing permissions
            cursor.execute(
                "DELETE FROM collection_group_access WHERE collection_id = %s",
                (str(collection_id),),
            )

            # Insert new permissions
            result = []
            for perm in permissions:
                group_id = perm.get("group_id")
                access_level = perm.get("access_level", "reader")

                if group_id:
                    cursor.execute(
                        """
                        INSERT INTO collection_group_access (collection_id, group_id, access_level, granted_by)
                        VALUES (%s, %s, %s, %s)
                        RETURNING collection_id, group_id, access_level, granted_by, granted_at
                        """,
                        (
                            str(collection_id),
                            str(group_id),
                            access_level,
                            str(granted_by) if granted_by else None,
                        ),
                    )
                    row = cursor.fetchone()

                    # Get group name
                    cursor.execute("SELECT name FROM groups WHERE id = %s", (str(group_id),))
                    group_row = cursor.fetchone()

                    result.append(CollectionPermission(
                        collection_id=row["collection_id"],
                        group_id=row["group_id"],
                        group_name=group_row["name"] if group_row else None,
                        access_level=DashboardAccessLevel(row["access_level"]),
                        granted_by=row["granted_by"],
                        granted_at=row["granted_at"],
                    ))

            return result

    def check_collection_access(
        self,
        user_id: UUID,
        collection_id: UUID,
        required_level: DashboardAccessLevel = DashboardAccessLevel.READER,
    ) -> bool:
        """Check if user has access to collection."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT has_collection_access(%s, %s, %s)",
                (str(user_id), str(collection_id), required_level.value),
            )
            result = cursor.fetchone()
            return result["has_collection_access"] if result else False

    # =========================================================================
    # Helper Methods
    # =========================================================================

    def _row_to_collection(self, row: dict) -> Collection:
        """Convert a database row to Collection model."""
        return Collection(
            id=row["id"],
            name=row["name"],
            description=row["description"],
            icon=row["icon"],
            parent_id=row["parent_id"],
            owner_id=row["owner_id"],
            is_public=row["is_public"],
            position=row["position"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_collection_summary(self, row: dict) -> CollectionSummary:
        """Convert a database row to CollectionSummary model."""
        return CollectionSummary(
            id=row["id"],
            name=row["name"],
            description=row["description"],
            icon=row["icon"],
            parent_id=row["parent_id"],
            is_public=row["is_public"],
            dashboard_count=row.get("dashboard_count", 0),
            child_count=row.get("child_count", 0),
            position=row["position"],
        )

    def _row_to_collection_item(self, row: dict) -> CollectionItem:
        """Convert a database row to CollectionItem model."""
        return CollectionItem(
            collection_id=row["collection_id"],
            dashboard_id=row["dashboard_id"],
            position=row["position"],
            added_at=row["added_at"],
            added_by=row.get("added_by"),
            dashboard_name=row.get("dashboard_name"),
            dashboard_description=row.get("dashboard_description"),
        )

    def _row_to_collection_permission(self, row: dict) -> CollectionPermission:
        """Convert a database row to CollectionPermission model."""
        return CollectionPermission(
            collection_id=row["collection_id"],
            group_id=row["group_id"],
            group_name=row.get("group_name"),
            access_level=DashboardAccessLevel(row["access_level"]),
            granted_by=row.get("granted_by"),
            granted_at=row["granted_at"],
        )
