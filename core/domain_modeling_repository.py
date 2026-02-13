"""Repository for Domain Modeling module database operations.

The Domain Modeling module provides a semantic layer for creating Business Entities
that abstract physical Iceberg tables into logical business concepts.
"""

import logging
from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from psycopg2.extras import Json, RealDictCursor

from core.base_repository import BaseRepository


def _serialize_for_json(obj: Any) -> Any:
    """Recursively convert UUIDs and datetimes to JSON-serializable types."""
    if isinstance(obj, UUID):
        return str(obj)
    elif isinstance(obj, datetime):
        return obj.isoformat()
    elif isinstance(obj, dict):
        return {k: _serialize_for_json(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [_serialize_for_json(item) for item in obj]
    return obj
from models.domain_modeling import (
    Cardinality,
    ChangeType,
    Domain,
    DomainCreate,
    DomainExport,
    DomainGroupAccess,
    DomainListFilters,
    DomainListResponse,
    DomainStatus,
    DomainSummary,
    DomainUpdate,
    DomainVersion,
    DomainVersionHistory,
    DomainVisibility,
    Entity,
    EntityCreate,
    EntityExport,
    EntityUpdate,
    FieldModel,
    FieldCreate,
    FieldUpdate,
    GeneratedView,
    JoinType,
    Metric,
    MetricAggregation,
    MetricCreate,
    MetricUpdate,
    Relationship,
    RelationshipCreate,
    RelationshipSuggestion,
    RelationshipUpdate,
    TableLink,
    TableLinkCreate,
    TableLinkUpdate,
    TableRole,
)

logger = logging.getLogger(__name__)


class DomainModelingRepository(BaseRepository):
    """Repository for Domain Modeling CRUD operations."""

    def __init__(self, connection_string: str = None):
        """Initialize the repository.

        Note: Domain Modeling data is stored in the Supabase App DB (port 5433).
        """
        super().__init__(connection_string, pool_type="app_db")

    # =========================================================================
    # Domain CRUD
    # =========================================================================

    def create_domain(self, domain: DomainCreate, owner_id: UUID) -> Domain:
        """Create a new domain."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO domains (name, namespace, display_name, description, catalog, owner_id, visibility)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id, name, namespace, display_name, description, catalog, owner_id,
                          visibility, status, version, created_at, updated_at
                """,
                (
                    domain.name,
                    domain.namespace,
                    domain.display_name,
                    domain.description,
                    domain.catalog,
                    str(owner_id),
                    domain.visibility.value,
                ),
            )
            row = cursor.fetchone()

            # Create initial version snapshot
            self._create_version_snapshot(
                cursor,
                row["id"],
                1,
                ChangeType.CREATE,
                owner_id,
                "Initial creation",
            )

            # Add group access if visibility is group
            groups = []
            if domain.visibility == DomainVisibility.GROUP and domain.group_ids:
                groups = self._set_group_access(cursor, row["id"], domain.group_ids, owner_id)

            return Domain(
                id=row["id"],
                name=row["name"],
                namespace=row["namespace"],
                display_name=row["display_name"],
                description=row["description"],
                catalog=row["catalog"],
                owner_id=row["owner_id"],
                visibility=DomainVisibility(row["visibility"]),
                status=DomainStatus(row["status"]),
                version=row["version"],
                groups=groups,
                entity_count=0,
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def get_domain(self, domain_id: UUID, user_id: Optional[UUID] = None) -> Optional[Domain]:
        """Get a domain by ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT d.id, d.name, d.namespace, d.display_name, d.description, d.catalog,
                       d.owner_id, d.visibility, d.status, d.version, d.created_at, d.updated_at,
                       COALESCE(u.display_name, u.email) as owner_name,
                       (SELECT COUNT(*) FROM domain_entities de WHERE de.domain_id = d.id) as entity_count
                FROM domains d
                LEFT JOIN public.users u ON u.id = d.owner_id
                WHERE d.id = %s
                """,
                (str(domain_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None

            # Check visibility
            if user_id and not self._can_view_domain(cursor, user_id, row):
                return None

            # Get group access
            groups = self._get_group_access(cursor, domain_id)

            return Domain(
                id=row["id"],
                name=row["name"],
                namespace=row["namespace"],
                display_name=row["display_name"],
                description=row["description"],
                catalog=row["catalog"],
                owner_id=row["owner_id"],
                owner_name=row["owner_name"],
                visibility=DomainVisibility(row["visibility"]),
                status=DomainStatus(row["status"]),
                version=row["version"],
                groups=groups,
                entity_count=row["entity_count"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def update_domain(
        self,
        domain_id: UUID,
        update: DomainUpdate,
        user_id: UUID,
    ) -> Optional[Domain]:
        """Update a domain (owner only)."""
        with self._get_cursor() as cursor:
            # Verify ownership
            cursor.execute(
                "SELECT owner_id, display_name, description, visibility, status FROM domains WHERE id = %s",
                (str(domain_id),),
            )
            current = cursor.fetchone()
            if not current or str(current["owner_id"]) != str(user_id):
                return None

            # Build update fields
            updates = []
            params = []

            if update.display_name is not None:
                updates.append("display_name = %s")
                params.append(update.display_name)

            if update.description is not None:
                updates.append("description = %s")
                params.append(update.description)

            if update.visibility is not None:
                updates.append("visibility = %s")
                params.append(update.visibility.value)

            if update.status is not None:
                updates.append("status = %s")
                params.append(update.status.value)

            if updates:
                params.append(str(domain_id))
                cursor.execute(
                    f"UPDATE domains SET {', '.join(updates)} WHERE id = %s",
                    params,
                )

            # Update group access if provided
            if update.group_ids is not None:
                self._set_group_access(cursor, domain_id, update.group_ids, user_id)

            return self.get_domain(domain_id, user_id)

    def delete_domain(self, domain_id: UUID, user_id: UUID) -> bool:
        """Delete a domain (owner only)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM domains WHERE id = %s AND owner_id = %s RETURNING id",
                (str(domain_id), str(user_id)),
            )
            return cursor.fetchone() is not None

    def list_domains(self, filters: DomainListFilters, user_id: UUID) -> DomainListResponse:
        """List domains with filters."""
        with self._get_cursor() as cursor:
            conditions = []
            params: list[Any] = []

            # Scope filtering
            if filters.scope == "my":
                conditions.append("d.owner_id = %s")
                params.append(str(user_id))
            elif filters.scope == "public":
                conditions.append("d.visibility = 'public'")
            else:
                # "all" - show domains user can access
                conditions.append("""
                    (d.owner_id = %s OR d.visibility = 'public' OR
                     (d.visibility = 'group' AND EXISTS (
                         SELECT 1 FROM domain_group_access dga
                         JOIN user_groups ug ON ug.group_id = dga.group_id
                         WHERE dga.domain_id = d.id AND ug.user_id = %s
                     )))
                """)
                params.extend([str(user_id), str(user_id)])

            # Catalog filter
            if filters.catalog:
                conditions.append("d.catalog = %s")
                params.append(filters.catalog)

            # Status filter
            if filters.status:
                conditions.append("d.status = %s")
                params.append(filters.status.value)

            # Visibility filter
            if filters.visibility:
                conditions.append("d.visibility = %s")
                params.append(filters.visibility.value)

            # Owner filter
            if filters.owner_id:
                conditions.append("d.owner_id = %s")
                params.append(str(filters.owner_id))

            # Search filter
            if filters.search:
                conditions.append("""
                    to_tsvector('english', coalesce(d.name, '') || ' ' ||
                    coalesce(d.display_name, '') || ' ' || coalesce(d.description, ''))
                    @@ plainto_tsquery('english', %s)
                """)
                params.append(filters.search)

            where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

            # Sorting
            sort_column = {
                "updated": "d.updated_at",
                "created": "d.created_at",
                "name": "d.name",
            }.get(filters.sort_by, "d.updated_at")
            sort_order = "DESC" if filters.sort_order == "desc" else "ASC"

            # Get total count
            cursor.execute(
                f"SELECT COUNT(*) FROM domains d {where_clause}",
                params,
            )
            total = cursor.fetchone()["count"]

            # Get paginated results
            offset = (filters.page - 1) * filters.limit
            query_params = params + [filters.limit, offset]

            cursor.execute(
                f"""
                SELECT d.id, d.name, d.namespace, d.display_name, d.description, d.catalog,
                       d.owner_id, d.visibility, d.status, d.version, d.created_at, d.updated_at,
                       COALESCE(u.display_name, u.email) as owner_name,
                       (SELECT COUNT(*) FROM domain_entities de WHERE de.domain_id = d.id) as entity_count
                FROM domains d
                LEFT JOIN public.users u ON u.id = d.owner_id
                {where_clause}
                ORDER BY {sort_column} {sort_order}
                LIMIT %s OFFSET %s
                """,
                query_params,
            )
            rows = cursor.fetchall()

            domains = [
                DomainSummary(
                    id=row["id"],
                    name=row["name"],
                    namespace=row["namespace"],
                    display_name=row["display_name"],
                    description=row["description"],
                    catalog=row["catalog"],
                    owner_id=row["owner_id"],
                    owner_name=row["owner_name"],
                    visibility=DomainVisibility(row["visibility"]),
                    status=DomainStatus(row["status"]),
                    version=row["version"],
                    entity_count=row["entity_count"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                )
                for row in rows
            ]

            return DomainListResponse(
                domains=domains,
                total=total,
                page=filters.page,
                limit=filters.limit,
                has_more=(filters.page * filters.limit) < total,
            )

    # =========================================================================
    # Entity CRUD
    # =========================================================================

    def create_entity(self, domain_id: UUID, entity: EntityCreate) -> Entity:
        """Create a new entity in a domain."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO domain_entities (domain_id, name, display_name, description, icon, color, position_x, position_y)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, domain_id, name, display_name, description, icon, color,
                          primary_table_id, position_x, position_y, created_at, updated_at
                """,
                (
                    str(domain_id),
                    entity.name,
                    entity.display_name,
                    entity.description,
                    entity.icon,
                    entity.color,
                    entity.position_x,
                    entity.position_y,
                ),
            )
            row = cursor.fetchone()

            return Entity(
                id=row["id"],
                domain_id=row["domain_id"],
                name=row["name"],
                display_name=row["display_name"],
                description=row["description"],
                icon=row["icon"],
                color=row["color"],
                primary_table_id=row["primary_table_id"],
                position_x=row["position_x"],
                position_y=row["position_y"],
                field_count=0,
                metric_count=0,
                table_link_count=0,
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def get_entity(self, entity_id: UUID) -> Optional[Entity]:
        """Get an entity by ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT de.id, de.domain_id, de.name, de.display_name, de.description, de.icon, de.color,
                       de.primary_table_id, de.position_x, de.position_y, de.created_at, de.updated_at,
                       (SELECT COUNT(*) FROM entity_fields ef WHERE ef.entity_id = de.id) as field_count,
                       (SELECT COUNT(*) FROM entity_metrics em WHERE em.entity_id = de.id) as metric_count,
                       (SELECT COUNT(*) FROM entity_table_links etl WHERE etl.entity_id = de.id) as table_link_count
                FROM domain_entities de
                WHERE de.id = %s
                """,
                (str(entity_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None

            return Entity(
                id=row["id"],
                domain_id=row["domain_id"],
                name=row["name"],
                display_name=row["display_name"],
                description=row["description"],
                icon=row["icon"],
                color=row["color"],
                primary_table_id=row["primary_table_id"],
                position_x=row["position_x"],
                position_y=row["position_y"],
                field_count=row["field_count"],
                metric_count=row["metric_count"],
                table_link_count=row["table_link_count"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def list_entities(self, domain_id: UUID) -> list[Entity]:
        """List all entities in a domain."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT de.id, de.domain_id, de.name, de.display_name, de.description, de.icon, de.color,
                       de.primary_table_id, de.position_x, de.position_y, de.created_at, de.updated_at,
                       (SELECT COUNT(*) FROM entity_fields ef WHERE ef.entity_id = de.id) as field_count,
                       (SELECT COUNT(*) FROM entity_metrics em WHERE em.entity_id = de.id) as metric_count,
                       (SELECT COUNT(*) FROM entity_table_links etl WHERE etl.entity_id = de.id) as table_link_count
                FROM domain_entities de
                WHERE de.domain_id = %s
                ORDER BY de.name
                """,
                (str(domain_id),),
            )
            return [
                Entity(
                    id=row["id"],
                    domain_id=row["domain_id"],
                    name=row["name"],
                    display_name=row["display_name"],
                    description=row["description"],
                    icon=row["icon"],
                    color=row["color"],
                    primary_table_id=row["primary_table_id"],
                    position_x=row["position_x"],
                    position_y=row["position_y"],
                    field_count=row["field_count"],
                    metric_count=row["metric_count"],
                    table_link_count=row["table_link_count"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                )
                for row in cursor.fetchall()
            ]

    def update_entity(self, entity_id: UUID, update: EntityUpdate) -> Optional[Entity]:
        """Update an entity."""
        with self._get_cursor() as cursor:
            updates = []
            params = []

            if update.display_name is not None:
                updates.append("display_name = %s")
                params.append(update.display_name)

            if update.description is not None:
                updates.append("description = %s")
                params.append(update.description)

            if update.icon is not None:
                updates.append("icon = %s")
                params.append(update.icon)

            if update.color is not None:
                updates.append("color = %s")
                params.append(update.color)

            if update.primary_table_id is not None:
                updates.append("primary_table_id = %s")
                params.append(str(update.primary_table_id))

            if not updates:
                return self.get_entity(entity_id)

            params.append(str(entity_id))
            cursor.execute(
                f"UPDATE domain_entities SET {', '.join(updates)} WHERE id = %s RETURNING id",
                params,
            )
            if not cursor.fetchone():
                return None

            return self.get_entity(entity_id)

    def update_entity_position(self, entity_id: UUID, x: float, y: float) -> bool:
        """Update entity canvas position."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE domain_entities SET position_x = %s, position_y = %s WHERE id = %s RETURNING id",
                (x, y, str(entity_id)),
            )
            return cursor.fetchone() is not None

    def delete_entity(self, entity_id: UUID) -> bool:
        """Delete an entity."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM domain_entities WHERE id = %s RETURNING id",
                (str(entity_id),),
            )
            return cursor.fetchone() is not None

    # =========================================================================
    # Table Link CRUD
    # =========================================================================

    def create_table_link(self, entity_id: UUID, link: TableLinkCreate) -> TableLink:
        """Create a table link."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO entity_table_links (entity_id, table_identifier, alias, role, primary_key, position_x, position_y)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id, entity_id, table_identifier, alias, role, primary_key, position_x, position_y, created_at
                """,
                (
                    str(entity_id),
                    link.table_identifier,
                    link.alias,
                    link.role.value,
                    Json(link.primary_key),
                    link.position_x,
                    link.position_y,
                ),
            )
            row = cursor.fetchone()

            return TableLink(
                id=row["id"],
                entity_id=row["entity_id"],
                table_identifier=row["table_identifier"],
                alias=row["alias"],
                role=TableRole(row["role"]),
                primary_key=row["primary_key"] or [],
                position_x=row["position_x"],
                position_y=row["position_y"],
                created_at=row["created_at"],
            )

    def get_table_link(self, link_id: UUID) -> Optional[TableLink]:
        """Get a table link by ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, entity_id, table_identifier, alias, role, primary_key, position_x, position_y, created_at
                FROM entity_table_links WHERE id = %s
                """,
                (str(link_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None

            return TableLink(
                id=row["id"],
                entity_id=row["entity_id"],
                table_identifier=row["table_identifier"],
                alias=row["alias"],
                role=TableRole(row["role"]),
                primary_key=row["primary_key"] or [],
                position_x=row["position_x"],
                position_y=row["position_y"],
                created_at=row["created_at"],
            )

    def list_table_links(self, entity_id: UUID) -> list[TableLink]:
        """List all table links for an entity."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, entity_id, table_identifier, alias, role, primary_key, position_x, position_y, created_at
                FROM entity_table_links WHERE entity_id = %s
                ORDER BY created_at
                """,
                (str(entity_id),),
            )
            return [
                TableLink(
                    id=row["id"],
                    entity_id=row["entity_id"],
                    table_identifier=row["table_identifier"],
                    alias=row["alias"],
                    role=TableRole(row["role"]),
                    primary_key=row["primary_key"] or [],
                    position_x=row["position_x"],
                    position_y=row["position_y"],
                    created_at=row["created_at"],
                )
                for row in cursor.fetchall()
            ]

    def update_table_link(self, link_id: UUID, update: TableLinkUpdate) -> Optional[TableLink]:
        """Update a table link."""
        with self._get_cursor() as cursor:
            updates = []
            params = []

            if update.role is not None:
                updates.append("role = %s")
                params.append(update.role.value)

            if update.primary_key is not None:
                updates.append("primary_key = %s")
                params.append(Json(update.primary_key))

            if update.position_x is not None:
                updates.append("position_x = %s")
                params.append(update.position_x)

            if update.position_y is not None:
                updates.append("position_y = %s")
                params.append(update.position_y)

            if not updates:
                return self.get_table_link(link_id)

            params.append(str(link_id))
            cursor.execute(
                f"UPDATE entity_table_links SET {', '.join(updates)} WHERE id = %s RETURNING id",
                params,
            )
            if not cursor.fetchone():
                return None

            return self.get_table_link(link_id)

    def delete_table_link(self, link_id: UUID) -> bool:
        """Delete a table link."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM entity_table_links WHERE id = %s RETURNING id",
                (str(link_id),),
            )
            return cursor.fetchone() is not None

    # =========================================================================
    # Relationship CRUD
    # =========================================================================

    def create_relationship(self, entity_id: UUID, rel: RelationshipCreate) -> Relationship:
        """Create a relationship between table links."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO entity_table_relationships
                    (entity_id, source_table_id, target_table_id, source_columns, target_columns, join_type, cardinality)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id, entity_id, source_table_id, target_table_id, source_columns, target_columns,
                          join_type, cardinality, created_at
                """,
                (
                    str(entity_id),
                    str(rel.source_table_id),
                    str(rel.target_table_id),
                    Json(rel.source_columns),
                    Json(rel.target_columns),
                    rel.join_type.value,
                    rel.cardinality.value,
                ),
            )
            row = cursor.fetchone()

            return Relationship(
                id=row["id"],
                entity_id=row["entity_id"],
                source_table_id=row["source_table_id"],
                target_table_id=row["target_table_id"],
                source_columns=row["source_columns"] or [],
                target_columns=row["target_columns"] or [],
                join_type=JoinType(row["join_type"]),
                cardinality=Cardinality(row["cardinality"]),
                created_at=row["created_at"],
            )

    def list_relationships(self, entity_id: UUID) -> list[Relationship]:
        """List all relationships for an entity."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, entity_id, source_table_id, target_table_id, source_columns, target_columns,
                       join_type, cardinality, created_at
                FROM entity_table_relationships WHERE entity_id = %s
                ORDER BY created_at
                """,
                (str(entity_id),),
            )
            return [
                Relationship(
                    id=row["id"],
                    entity_id=row["entity_id"],
                    source_table_id=row["source_table_id"],
                    target_table_id=row["target_table_id"],
                    source_columns=row["source_columns"] or [],
                    target_columns=row["target_columns"] or [],
                    join_type=JoinType(row["join_type"]),
                    cardinality=Cardinality(row["cardinality"]),
                    created_at=row["created_at"],
                )
                for row in cursor.fetchall()
            ]

    def update_relationship(self, rel_id: UUID, update: RelationshipUpdate) -> Optional[Relationship]:
        """Update a relationship."""
        with self._get_cursor() as cursor:
            updates = []
            params = []

            if update.source_columns is not None:
                updates.append("source_columns = %s")
                params.append(Json(update.source_columns))

            if update.target_columns is not None:
                updates.append("target_columns = %s")
                params.append(Json(update.target_columns))

            if update.join_type is not None:
                updates.append("join_type = %s")
                params.append(update.join_type.value)

            if update.cardinality is not None:
                updates.append("cardinality = %s")
                params.append(update.cardinality.value)

            if not updates:
                return self._get_relationship(cursor, rel_id)

            params.append(str(rel_id))
            cursor.execute(
                f"UPDATE entity_table_relationships SET {', '.join(updates)} WHERE id = %s RETURNING id",
                params,
            )
            if not cursor.fetchone():
                return None

            return self._get_relationship(cursor, rel_id)

    def delete_relationship(self, rel_id: UUID) -> bool:
        """Delete a relationship."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM entity_table_relationships WHERE id = %s RETURNING id",
                (str(rel_id),),
            )
            return cursor.fetchone() is not None

    def suggest_relationships(self, entity_id: UUID) -> list[RelationshipSuggestion]:
        """Suggest relationships based on column name matching."""
        with self._get_cursor() as cursor:
            # Get all table links for this entity
            table_links = self.list_table_links(entity_id)
            if len(table_links) < 2:
                return []

            suggestions = []

            # For each pair of tables, look for potential join columns
            for i, source in enumerate(table_links):
                for target in table_links[i + 1:]:
                    # Get columns from each table (would need catalog access in real impl)
                    # For now, suggest based on primary key naming conventions
                    source_pk = source.primary_key
                    if source_pk:
                        # Look for foreign key pattern: source primary key in target
                        for pk_col in source_pk:
                            # Check if target might have a foreign key like source_alias_pk_col
                            fk_candidates = [
                                f"{source.alias}_{pk_col}",
                                f"{source.alias}_id",
                                pk_col,
                            ]
                            for fk in fk_candidates:
                                suggestions.append(
                                    RelationshipSuggestion(
                                        source_table_id=source.id,
                                        target_table_id=target.id,
                                        source_column=pk_col,
                                        target_column=fk,
                                        confidence=0.7 if fk == f"{source.alias}_{pk_col}" else 0.5,
                                        reason=f"Potential FK: {target.alias}.{fk} -> {source.alias}.{pk_col}",
                                    )
                                )

            return suggestions[:10]  # Limit to top 10 suggestions

    # =========================================================================
    # Field CRUD
    # =========================================================================

    def create_field(self, entity_id: UUID, field: FieldCreate) -> FieldModel:
        """Create a field."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO entity_fields
                    (entity_id, name, display_name, description, source_table_id, source_column,
                     expression, data_type, is_dimension, is_visible, format, sort_order)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, entity_id, name, display_name, description, source_table_id, source_column,
                          expression, data_type, is_dimension, is_visible, format, sort_order, created_at
                """,
                (
                    str(entity_id),
                    field.name,
                    field.display_name,
                    field.description,
                    str(field.source_table_id) if field.source_table_id else None,
                    field.source_column,
                    field.expression,
                    field.data_type,
                    field.is_dimension,
                    field.is_visible,
                    field.format,
                    field.sort_order,
                ),
            )
            row = cursor.fetchone()

            return FieldModel(
                id=row["id"],
                entity_id=row["entity_id"],
                name=row["name"],
                display_name=row["display_name"],
                description=row["description"],
                source_table_id=row["source_table_id"],
                source_column=row["source_column"],
                expression=row["expression"],
                data_type=row["data_type"],
                is_dimension=row["is_dimension"],
                is_visible=row["is_visible"],
                format=row["format"],
                sort_order=row["sort_order"],
                created_at=row["created_at"],
            )

    def list_fields(self, entity_id: UUID) -> list[FieldModel]:
        """List all fields for an entity."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, entity_id, name, display_name, description, source_table_id, source_column,
                       expression, data_type, is_dimension, is_visible, format, sort_order, created_at
                FROM entity_fields WHERE entity_id = %s
                ORDER BY sort_order, name
                """,
                (str(entity_id),),
            )
            return [
                FieldModel(
                    id=row["id"],
                    entity_id=row["entity_id"],
                    name=row["name"],
                    display_name=row["display_name"],
                    description=row["description"],
                    source_table_id=row["source_table_id"],
                    source_column=row["source_column"],
                    expression=row["expression"],
                    data_type=row["data_type"],
                    is_dimension=row["is_dimension"],
                    is_visible=row["is_visible"],
                    format=row["format"],
                    sort_order=row["sort_order"],
                    created_at=row["created_at"],
                )
                for row in cursor.fetchall()
            ]

    def update_field(self, field_id: UUID, update: FieldUpdate) -> Optional[FieldModel]:
        """Update a field."""
        with self._get_cursor() as cursor:
            updates = []
            params = []

            if update.display_name is not None:
                updates.append("display_name = %s")
                params.append(update.display_name)

            if update.description is not None:
                updates.append("description = %s")
                params.append(update.description)

            if update.expression is not None:
                updates.append("expression = %s")
                params.append(update.expression)

            if update.is_dimension is not None:
                updates.append("is_dimension = %s")
                params.append(update.is_dimension)

            if update.is_visible is not None:
                updates.append("is_visible = %s")
                params.append(update.is_visible)

            if update.format is not None:
                updates.append("format = %s")
                params.append(update.format)

            if update.sort_order is not None:
                updates.append("sort_order = %s")
                params.append(update.sort_order)

            if not updates:
                return self._get_field(cursor, field_id)

            params.append(str(field_id))
            cursor.execute(
                f"UPDATE entity_fields SET {', '.join(updates)} WHERE id = %s RETURNING id",
                params,
            )
            if not cursor.fetchone():
                return None

            return self._get_field(cursor, field_id)

    def delete_field(self, field_id: UUID) -> bool:
        """Delete a field."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM entity_fields WHERE id = %s RETURNING id",
                (str(field_id),),
            )
            return cursor.fetchone() is not None

    def reorder_fields(self, entity_id: UUID, field_ids: list[UUID]) -> list[FieldModel]:
        """Reorder fields by updating sort_order."""
        with self._get_cursor() as cursor:
            for i, field_id in enumerate(field_ids):
                cursor.execute(
                    "UPDATE entity_fields SET sort_order = %s WHERE id = %s AND entity_id = %s",
                    (i, str(field_id), str(entity_id)),
                )
            return self.list_fields(entity_id)

    # =========================================================================
    # Metric CRUD
    # =========================================================================

    def create_metric(self, entity_id: UUID, metric: MetricCreate) -> Metric:
        """Create a metric."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO entity_metrics
                    (entity_id, name, display_name, description, expression, data_type,
                     format, aggregation, is_additive, filters, sort_order)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, entity_id, name, display_name, description, expression, data_type,
                          format, aggregation, is_additive, filters, depends_on, sort_order,
                          created_at, updated_at
                """,
                (
                    str(entity_id),
                    metric.name,
                    metric.display_name,
                    metric.description,
                    metric.expression,
                    metric.data_type,
                    metric.format,
                    metric.aggregation.value,
                    metric.is_additive,
                    Json(metric.filters) if metric.filters else None,
                    metric.sort_order,
                ),
            )
            row = cursor.fetchone()

            return Metric(
                id=row["id"],
                entity_id=row["entity_id"],
                name=row["name"],
                display_name=row["display_name"],
                description=row["description"],
                expression=row["expression"],
                data_type=row["data_type"],
                format=row["format"],
                aggregation=MetricAggregation(row["aggregation"]),
                is_additive=row["is_additive"],
                filters=row["filters"],
                depends_on=row["depends_on"] or [],
                sort_order=row["sort_order"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def get_metric(self, metric_id: UUID) -> Optional[Metric]:
        """Get a metric by ID."""
        with self._get_cursor() as cursor:
            return self._get_metric(cursor, metric_id)

    def list_metrics(self, entity_id: UUID) -> list[Metric]:
        """List all metrics for an entity."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, entity_id, name, display_name, description, expression, data_type,
                       format, aggregation, is_additive, filters, depends_on, sort_order,
                       created_at, updated_at
                FROM entity_metrics WHERE entity_id = %s
                ORDER BY sort_order, name
                """,
                (str(entity_id),),
            )
            return [
                Metric(
                    id=row["id"],
                    entity_id=row["entity_id"],
                    name=row["name"],
                    display_name=row["display_name"],
                    description=row["description"],
                    expression=row["expression"],
                    data_type=row["data_type"],
                    format=row["format"],
                    aggregation=MetricAggregation(row["aggregation"]),
                    is_additive=row["is_additive"],
                    filters=row["filters"],
                    depends_on=row["depends_on"] or [],
                    sort_order=row["sort_order"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                )
                for row in cursor.fetchall()
            ]

    def update_metric(self, metric_id: UUID, update: MetricUpdate) -> Optional[Metric]:
        """Update a metric."""
        with self._get_cursor() as cursor:
            updates = []
            params = []

            if update.display_name is not None:
                updates.append("display_name = %s")
                params.append(update.display_name)

            if update.description is not None:
                updates.append("description = %s")
                params.append(update.description)

            if update.expression is not None:
                updates.append("expression = %s")
                params.append(update.expression)

            if update.data_type is not None:
                updates.append("data_type = %s")
                params.append(update.data_type)

            if update.format is not None:
                updates.append("format = %s")
                params.append(update.format)

            if update.aggregation is not None:
                updates.append("aggregation = %s")
                params.append(update.aggregation.value)

            if update.is_additive is not None:
                updates.append("is_additive = %s")
                params.append(update.is_additive)

            if update.filters is not None:
                updates.append("filters = %s")
                params.append(Json(update.filters))

            if update.sort_order is not None:
                updates.append("sort_order = %s")
                params.append(update.sort_order)

            if not updates:
                return self._get_metric(cursor, metric_id)

            params.append(str(metric_id))
            cursor.execute(
                f"UPDATE entity_metrics SET {', '.join(updates)} WHERE id = %s RETURNING id",
                params,
            )
            if not cursor.fetchone():
                return None

            return self._get_metric(cursor, metric_id)

    def delete_metric(self, metric_id: UUID) -> bool:
        """Delete a metric."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM entity_metrics WHERE id = %s RETURNING id",
                (str(metric_id),),
            )
            return cursor.fetchone() is not None

    # =========================================================================
    # Version History
    # =========================================================================

    def get_version_history(self, domain_id: UUID) -> DomainVersionHistory:
        """Get version history for a domain."""
        with self._get_cursor() as cursor:
            # Get current version
            cursor.execute(
                "SELECT version FROM domains WHERE id = %s",
                (str(domain_id),),
            )
            row = cursor.fetchone()
            current_version = row["version"] if row else 1

            # Get versions
            cursor.execute(
                """
                SELECT dv.id, dv.domain_id, dv.version, dv.change_type, dv.change_reason,
                       dv.created_by, dv.created_at, COALESCE(u.display_name, u.email) as created_by_name
                FROM domain_versions dv
                LEFT JOIN public.users u ON u.id = dv.created_by
                WHERE dv.domain_id = %s
                ORDER BY dv.version DESC
                LIMIT 50
                """,
                (str(domain_id),),
            )
            versions = [
                DomainVersion(
                    id=row["id"],
                    domain_id=row["domain_id"],
                    version=row["version"],
                    change_type=ChangeType(row["change_type"]),
                    change_reason=row["change_reason"],
                    created_by=row["created_by"],
                    created_by_name=row["created_by_name"],
                    created_at=row["created_at"],
                )
                for row in cursor.fetchall()
            ]

            return DomainVersionHistory(
                domain_id=domain_id,
                current_version=current_version,
                versions=versions,
            )

    def get_version_snapshot(self, domain_id: UUID, version: int) -> Optional[dict]:
        """Get a version snapshot."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT snapshot FROM domain_versions WHERE domain_id = %s AND version = %s",
                (str(domain_id), version),
            )
            row = cursor.fetchone()
            return row["snapshot"] if row else None

    # =========================================================================
    # Generated Views
    # =========================================================================

    def save_generated_view(
        self,
        domain_id: UUID,
        entity_id: UUID,
        view_identifier: str,
        sql: str,
        schema: list[dict],
        version: int,
    ) -> GeneratedView:
        """Save a generated view record.

        Uses upsert to handle re-publishing the same version (e.g., after a partial failure).
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO domain_generated_views
                    (domain_id, entity_id, view_identifier, generated_sql, schema, version)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (entity_id, version) DO UPDATE
                SET view_identifier = EXCLUDED.view_identifier,
                    generated_sql = EXCLUDED.generated_sql,
                    schema = EXCLUDED.schema,
                    generated_at = NOW()
                RETURNING id, domain_id, entity_id, view_identifier, generated_sql, schema, version, generated_at
                """,
                (
                    str(domain_id),
                    str(entity_id),
                    view_identifier,
                    sql,
                    Json(schema),
                    version,
                ),
            )
            row = cursor.fetchone()

            return GeneratedView(
                id=row["id"],
                domain_id=row["domain_id"],
                entity_id=row["entity_id"],
                view_identifier=row["view_identifier"],
                generated_sql=row["generated_sql"],
                schema_=row["schema"],
                version=row["version"],
                generated_at=row["generated_at"],
            )

    def list_generated_views(self, domain_id: UUID) -> list[GeneratedView]:
        """List all generated views for a domain."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, domain_id, entity_id, view_identifier, generated_sql, schema, version, generated_at
                FROM domain_generated_views
                WHERE domain_id = %s
                ORDER BY generated_at DESC
                """,
                (str(domain_id),),
            )
            return [
                GeneratedView(
                    id=row["id"],
                    domain_id=row["domain_id"],
                    entity_id=row["entity_id"],
                    view_identifier=row["view_identifier"],
                    generated_sql=row["generated_sql"],
                    schema_=row["schema"],
                    version=row["version"],
                    generated_at=row["generated_at"],
                )
                for row in cursor.fetchall()
            ]

    # =========================================================================
    # Export/Import
    # =========================================================================

    def export_domain(self, domain_id: UUID) -> Optional[DomainExport]:
        """Export a domain with all its entities."""
        domain = self.get_domain(domain_id)
        if not domain:
            return None

        entities = []
        for entity in self.list_entities(domain_id):
            table_links = self.list_table_links(entity.id)
            relationships = self.list_relationships(entity.id)
            fields = self.list_fields(entity.id)
            metrics = self.list_metrics(entity.id)

            entities.append(
                EntityExport(
                    name=entity.name,
                    display_name=entity.display_name,
                    description=entity.description,
                    icon=entity.icon,
                    color=entity.color,
                    position_x=entity.position_x,
                    position_y=entity.position_y,
                    table_links=[tl.model_dump() for tl in table_links],
                    relationships=[r.model_dump() for r in relationships],
                    fields=[f.model_dump() for f in fields],
                    metrics=[m.model_dump() for m in metrics],
                )
            )

        return DomainExport(
            name=domain.name,
            namespace=domain.namespace,
            display_name=domain.display_name,
            description=domain.description,
            catalog=domain.catalog,
            visibility=domain.visibility,
            entities=entities,
            version=domain.version,
            exported_at=datetime.now(),
        )

    # =========================================================================
    # Helper Methods
    # =========================================================================

    def _can_view_domain(
        self,
        cursor: RealDictCursor,
        user_id: UUID,
        domain_row: dict,
    ) -> bool:
        """Check if user can view a domain."""
        # Owner can always view
        if str(domain_row["owner_id"]) == str(user_id):
            return True

        visibility = domain_row["visibility"]

        if visibility == "public":
            return True
        elif visibility == "group":
            # Check group membership
            cursor.execute(
                """
                SELECT 1 FROM domain_group_access dga
                JOIN user_groups ug ON ug.group_id = dga.group_id
                WHERE dga.domain_id = %s AND ug.user_id = %s
                LIMIT 1
                """,
                (str(domain_row["id"]), str(user_id)),
            )
            return cursor.fetchone() is not None
        else:
            return False

    def _get_group_access(self, cursor: RealDictCursor, domain_id: UUID) -> list[DomainGroupAccess]:
        """Get groups with access to a domain."""
        cursor.execute(
            """
            SELECT dga.group_id, g.name as group_name, dga.granted_at, dga.granted_by
            FROM domain_group_access dga
            LEFT JOIN groups g ON g.id = dga.group_id
            WHERE dga.domain_id = %s
            ORDER BY g.name
            """,
            (str(domain_id),),
        )
        return [
            DomainGroupAccess(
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
        domain_id: UUID,
        group_ids: list[UUID],
        granted_by: UUID,
    ) -> list[DomainGroupAccess]:
        """Set group access for a domain (replaces existing)."""
        # Remove existing access
        cursor.execute(
            "DELETE FROM domain_group_access WHERE domain_id = %s",
            (str(domain_id),),
        )

        # Add new access
        for group_id in group_ids:
            cursor.execute(
                """
                INSERT INTO domain_group_access (domain_id, group_id, granted_by)
                VALUES (%s, %s, %s)
                ON CONFLICT DO NOTHING
                """,
                (str(domain_id), str(group_id), str(granted_by)),
            )

        return self._get_group_access(cursor, domain_id)

    def _create_version_snapshot(
        self,
        cursor: RealDictCursor,
        domain_id: UUID,
        version: int,
        change_type: ChangeType,
        created_by: UUID,
        change_reason: Optional[str] = None,
    ) -> None:
        """Create a version snapshot."""
        # Build snapshot from current state
        snapshot = self._build_domain_snapshot(cursor, domain_id)

        cursor.execute(
            """
            INSERT INTO domain_versions (domain_id, version, snapshot, change_type, change_reason, created_by)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (domain_id, version) DO UPDATE
            SET snapshot = EXCLUDED.snapshot, change_type = EXCLUDED.change_type,
                change_reason = EXCLUDED.change_reason, created_by = EXCLUDED.created_by
            """,
            (
                str(domain_id),
                version,
                Json(_serialize_for_json(snapshot)),
                change_type.value,
                change_reason,
                str(created_by),
            ),
        )

    def _build_domain_snapshot(self, cursor: RealDictCursor, domain_id: UUID) -> dict:
        """Build a complete snapshot of domain state."""
        # Get domain
        cursor.execute(
            "SELECT * FROM domains WHERE id = %s",
            (str(domain_id),),
        )
        domain_row = cursor.fetchone()
        if not domain_row:
            return {}

        # Get entities
        cursor.execute(
            "SELECT * FROM domain_entities WHERE domain_id = %s",
            (str(domain_id),),
        )
        entities = cursor.fetchall()

        entity_data = []
        for entity in entities:
            entity_id = str(entity["id"])

            # Get table links
            cursor.execute(
                "SELECT * FROM entity_table_links WHERE entity_id = %s",
                (entity_id,),
            )
            table_links = cursor.fetchall()

            # Get relationships
            cursor.execute(
                "SELECT * FROM entity_table_relationships WHERE entity_id = %s",
                (entity_id,),
            )
            relationships = cursor.fetchall()

            # Get fields
            cursor.execute(
                "SELECT * FROM entity_fields WHERE entity_id = %s",
                (entity_id,),
            )
            fields = cursor.fetchall()

            # Get metrics
            cursor.execute(
                "SELECT * FROM entity_metrics WHERE entity_id = %s",
                (entity_id,),
            )
            metrics = cursor.fetchall()

            entity_data.append({
                "entity": dict(entity),
                "table_links": [dict(tl) for tl in table_links],
                "relationships": [dict(r) for r in relationships],
                "fields": [dict(f) for f in fields],
                "metrics": [dict(m) for m in metrics],
            })

        return {
            "domain": dict(domain_row),
            "entities": entity_data,
        }

    def _get_relationship(self, cursor: RealDictCursor, rel_id: UUID) -> Optional[Relationship]:
        """Get a relationship by ID."""
        cursor.execute(
            """
            SELECT id, entity_id, source_table_id, target_table_id, source_columns, target_columns,
                   join_type, cardinality, created_at
            FROM entity_table_relationships WHERE id = %s
            """,
            (str(rel_id),),
        )
        row = cursor.fetchone()
        if not row:
            return None

        return Relationship(
            id=row["id"],
            entity_id=row["entity_id"],
            source_table_id=row["source_table_id"],
            target_table_id=row["target_table_id"],
            source_columns=row["source_columns"] or [],
            target_columns=row["target_columns"] or [],
            join_type=JoinType(row["join_type"]),
            cardinality=Cardinality(row["cardinality"]),
            created_at=row["created_at"],
        )

    def _get_field(self, cursor: RealDictCursor, field_id: UUID) -> Optional[FieldModel]:
        """Get a field by ID."""
        cursor.execute(
            """
            SELECT id, entity_id, name, display_name, description, source_table_id, source_column,
                   expression, data_type, is_dimension, is_visible, format, sort_order, created_at
            FROM entity_fields WHERE id = %s
            """,
            (str(field_id),),
        )
        row = cursor.fetchone()
        if not row:
            return None

        return FieldModel(
            id=row["id"],
            entity_id=row["entity_id"],
            name=row["name"],
            display_name=row["display_name"],
            description=row["description"],
            source_table_id=row["source_table_id"],
            source_column=row["source_column"],
            expression=row["expression"],
            data_type=row["data_type"],
            is_dimension=row["is_dimension"],
            is_visible=row["is_visible"],
            format=row["format"],
            sort_order=row["sort_order"],
            created_at=row["created_at"],
        )

    def _get_metric(self, cursor: RealDictCursor, metric_id: UUID) -> Optional[Metric]:
        """Get a metric by ID."""
        cursor.execute(
            """
            SELECT id, entity_id, name, display_name, description, expression, data_type,
                   format, aggregation, is_additive, filters, depends_on, sort_order,
                   created_at, updated_at
            FROM entity_metrics WHERE id = %s
            """,
            (str(metric_id),),
        )
        row = cursor.fetchone()
        if not row:
            return None

        return Metric(
            id=row["id"],
            entity_id=row["entity_id"],
            name=row["name"],
            display_name=row["display_name"],
            description=row["description"],
            expression=row["expression"],
            data_type=row["data_type"],
            format=row["format"],
            aggregation=MetricAggregation(row["aggregation"]),
            is_additive=row["is_additive"],
            filters=row["filters"],
            depends_on=row["depends_on"] or [],
            sort_order=row["sort_order"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def restore_from_snapshot(
        self,
        domain_id: UUID,
        snapshot: dict,
        user_id: UUID,
        reason: Optional[str] = None,
    ) -> bool:
        """Restore a domain from a version snapshot.

        This deletes all current entities and recreates them from the snapshot.

        Args:
            domain_id: The domain ID
            snapshot: The snapshot dict containing domain and entities data
            user_id: The user performing the restore
            reason: Optional reason for the rollback

        Returns:
            True if successful, False otherwise
        """
        with self._get_cursor() as cursor:
            try:
                # 1. Delete all current entities (cascades to table_links, relationships, fields, metrics)
                cursor.execute(
                    "DELETE FROM domain_entities WHERE domain_id = %s",
                    (str(domain_id),),
                )

                # 2. Restore entities from snapshot
                entities_data = snapshot.get("entities", [])

                # Map old entity IDs to new entity IDs
                entity_id_map: dict[str, UUID] = {}

                for entity_snapshot in entities_data:
                    entity_row = entity_snapshot.get("entity", {})

                    # Create entity with new ID but same data
                    cursor.execute(
                        """
                        INSERT INTO domain_entities (domain_id, name, display_name, description, icon, color, position_x, position_y)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        RETURNING id
                        """,
                        (
                            str(domain_id),
                            entity_row.get("name"),
                            entity_row.get("display_name"),
                            entity_row.get("description"),
                            entity_row.get("icon"),
                            entity_row.get("color"),
                            entity_row.get("position_x", 0),
                            entity_row.get("position_y", 0),
                        ),
                    )
                    new_entity_id = cursor.fetchone()["id"]
                    old_entity_id = str(entity_row.get("id"))
                    entity_id_map[old_entity_id] = new_entity_id

                    # Map old table link IDs to new table link IDs (for relationships)
                    table_link_id_map: dict[str, UUID] = {}

                    # Restore table links
                    for tl in entity_snapshot.get("table_links", []):
                        cursor.execute(
                            """
                            INSERT INTO entity_table_links
                                (entity_id, table_identifier, alias, role, primary_key, position_x, position_y)
                            VALUES (%s, %s, %s, %s, %s, %s, %s)
                            RETURNING id
                            """,
                            (
                                str(new_entity_id),
                                tl.get("table_identifier"),
                                tl.get("alias"),
                                tl.get("role"),
                                Json(tl.get("primary_key", [])),
                                tl.get("position_x", 0),
                                tl.get("position_y", 0),
                            ),
                        )
                        new_tl_id = cursor.fetchone()["id"]
                        old_tl_id = str(tl.get("id"))
                        table_link_id_map[old_tl_id] = new_tl_id

                    # Restore relationships
                    for rel in entity_snapshot.get("relationships", []):
                        old_source_id = str(rel.get("source_table_id"))
                        old_target_id = str(rel.get("target_table_id"))

                        # Map to new table link IDs
                        new_source_id = table_link_id_map.get(old_source_id)
                        new_target_id = table_link_id_map.get(old_target_id)

                        if new_source_id and new_target_id:
                            cursor.execute(
                                """
                                INSERT INTO entity_table_relationships
                                    (entity_id, source_table_id, target_table_id, source_columns, target_columns, join_type, cardinality)
                                VALUES (%s, %s, %s, %s, %s, %s, %s)
                                """,
                                (
                                    str(new_entity_id),
                                    str(new_source_id),
                                    str(new_target_id),
                                    Json(rel.get("source_columns", [])),
                                    Json(rel.get("target_columns", [])),
                                    rel.get("join_type", "left"),
                                    rel.get("cardinality", "many_to_one"),
                                ),
                            )

                    # Restore fields
                    for field in entity_snapshot.get("fields", []):
                        old_source_table_id = str(field.get("source_table_id")) if field.get("source_table_id") else None
                        new_source_table_id = table_link_id_map.get(old_source_table_id) if old_source_table_id else None

                        cursor.execute(
                            """
                            INSERT INTO entity_fields
                                (entity_id, name, display_name, description, source_table_id, source_column,
                                 data_type, is_dimension, is_visible, format, sort_order)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                            """,
                            (
                                str(new_entity_id),
                                field.get("name"),
                                field.get("display_name"),
                                field.get("description"),
                                str(new_source_table_id) if new_source_table_id else None,
                                field.get("source_column"),
                                field.get("data_type"),
                                field.get("is_dimension", True),
                                field.get("is_visible", True),
                                field.get("format"),
                                field.get("sort_order", 0),
                            ),
                        )

                    # Restore metrics
                    for metric in entity_snapshot.get("metrics", []):
                        filters_val = metric.get("filters")
                        cursor.execute(
                            """
                            INSERT INTO entity_metrics
                                (entity_id, name, display_name, description, expression, data_type,
                                 format, aggregation, is_additive, filters, depends_on, sort_order)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                            """,
                            (
                                str(new_entity_id),
                                metric.get("name"),
                                metric.get("display_name"),
                                metric.get("description"),
                                metric.get("expression"),
                                metric.get("data_type"),
                                metric.get("format"),
                                metric.get("aggregation", "sum"),
                                metric.get("is_additive", True),
                                Json(filters_val) if filters_val else None,
                                Json(metric.get("depends_on", [])),
                                metric.get("sort_order", 0),
                            ),
                        )

                # 3. Create a new version record for the rollback
                cursor.execute(
                    "SELECT version FROM domains WHERE id = %s",
                    (str(domain_id),),
                )
                current_version = cursor.fetchone()["version"]
                new_version = current_version + 1

                # Update domain version
                cursor.execute(
                    "UPDATE domains SET version = %s WHERE id = %s",
                    (new_version, str(domain_id)),
                )

                # Create version record
                self._create_version_snapshot(
                    cursor,
                    domain_id,
                    new_version,
                    ChangeType.ROLLBACK,
                    user_id,
                    reason or "Rolled back to previous version",
                )

                return True

            except Exception as e:
                logger.error(f"Failed to restore from snapshot: {e}")
                raise
