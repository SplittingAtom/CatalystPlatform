"""Domain Modeling module API routes.

The Domain Modeling module provides a semantic layer for creating Business Entities
that abstract physical Iceberg tables into logical business concepts.
"""

import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

logger = logging.getLogger(__name__)

from api.middleware.auth import get_current_user
from config.settings import get_app_db_uri, get_catalog_db_uri
from core.domain_modeling_repository import DomainModelingRepository
from core.views_repository import ViewsRepository
from models.views import ViewCreate, ViewUpdate, ViewVisibility
from core.metric_expression_parser import validate_metric_expression
from core.view_sql_generator import generate_entity_sql
from models.auth import CurrentUser
from models.domain_modeling import (
    AvailableTablesResponse,
    Domain,
    DomainCreate,
    DomainExport,
    DomainListFilters,
    DomainListResponse,
    DomainStatus,
    DomainUpdate,
    DomainVersionHistory,
    DomainVisibility,
    Entity,
    EntityCreate,
    EntityPositionUpdate,
    EntityUpdate,
    FieldModel,
    FieldCreate,
    FieldReorder,
    FieldUpdate,
    GeneratedSql,
    Metric,
    MetricCreate,
    MetricUpdate,
    MetricValidationResult,
    PublishRequest,
    PublishResult,
    Relationship,
    RelationshipCreate,
    RelationshipSuggestion,
    RelationshipUpdate,
    RollbackRequest,
    TableInfo,
    TableLink,
    TableLinkCreate,
    TableLinkUpdate,
)

router = APIRouter(prefix="/api/domains", tags=["Domain Modeling"])

# Repository instance (initialized on first use)
_repository: Optional[DomainModelingRepository] = None


def get_repository() -> DomainModelingRepository:
    """Get or create the Domain Modeling repository instance."""
    global _repository
    if _repository is None:
        connection_string = get_app_db_uri()
        if not connection_string:
            raise HTTPException(
                status_code=500,
                detail="Application database not configured",
            )
        _repository = DomainModelingRepository(connection_string)
    return _repository


def get_config_repository():
    """Get the config repository for feature flag checks."""
    from core.config_repository import ConfigRepository

    connection_string = get_app_db_uri()
    if not connection_string:
        raise HTTPException(
            status_code=500,
            detail="Application database not configured",
        )
    return ConfigRepository(connection_string)


def require_domain_modeling_enabled():
    """Dependency to check if domain modeling feature is enabled."""
    config_repo = get_config_repository()
    flag = config_repo.get_flag("domain_modeling_enabled")
    if not flag or not flag.enabled:
        raise HTTPException(
            status_code=404,
            detail="Domain Modeling feature is not enabled",
        )


# Repository for Views module (uses Catalog DB, not App DB)
_views_repository: Optional[ViewsRepository] = None


def get_views_repository() -> ViewsRepository:
    """Get or create the Views repository instance.

    Note: Views are stored in the Iceberg Catalog DB (port 5432),
    not the Supabase App DB (port 5433).
    """
    global _views_repository
    if _views_repository is None:
        connection_string = get_catalog_db_uri()
        if not connection_string:
            raise HTTPException(
                status_code=500,
                detail="Catalog database not configured",
            )
        _views_repository = ViewsRepository(connection_string)
    return _views_repository


# ============================================================================
# Health Check
# ============================================================================


@router.get("/health")
def domains_health():
    """Check Domain Modeling module health."""
    repo = get_repository()
    db_ok = repo.health_check()

    # Check feature flag
    config_repo = get_config_repository()
    flag = config_repo.get_flag("domain_modeling_enabled")
    feature_enabled = flag.enabled if flag else False

    return {
        "status": "healthy" if db_ok else "unhealthy",
        "database": "connected" if db_ok else "disconnected",
        "feature_enabled": feature_enabled,
    }


# ============================================================================
# Available Tables (for sidebar)
# ============================================================================


@router.get("/available-tables", response_model=AvailableTablesResponse)
def get_available_tables(
    catalog: str = Query(..., description="Catalog to filter tables by (optional filter)"),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Get available tables in a catalog for linking to entities."""
    from core.catalog import Catalog

    try:
        iceberg_catalog = Catalog()
        tables = []

        for namespace in iceberg_catalog.list_namespaces():
            # namespace is a tuple like ("test", "bronze") or ("test", "baseball", "mlb")
            # First element is the actual catalog name
            if isinstance(namespace, (list, tuple)) and len(namespace) >= 2:
                actual_catalog = namespace[0]
                namespace_path = ".".join(namespace[1:]) if len(namespace) > 1 else namespace[0]
            else:
                # Fallback for string namespaces
                ns_str = str(namespace)
                parts = ns_str.split(".")
                actual_catalog = parts[0] if parts else catalog
                namespace_path = ".".join(parts[1:]) if len(parts) > 1 else ns_str

            # Build the full namespace string for API calls
            full_namespace = ".".join(namespace) if isinstance(namespace, (list, tuple)) else str(namespace)

            for table_name in iceberg_catalog.list_tables(full_namespace):
                table_identifier = f"{actual_catalog}.{namespace_path}.{table_name}"
                try:
                    table = iceberg_catalog.get_table(table_identifier)
                    schema = table.schema()
                    tables.append(
                        TableInfo(
                            identifier=table_identifier,
                            catalog=actual_catalog,
                            namespace=namespace_path,
                            name=table_name,
                            column_count=len(schema.fields),
                        )
                    )
                except Exception:
                    # Skip tables that can't be loaded
                    tables.append(
                        TableInfo(
                            identifier=table_identifier,
                            catalog=actual_catalog,
                            namespace=namespace_path,
                            name=table_name,
                            column_count=0,
                        )
                    )

        return AvailableTablesResponse(catalog=catalog, tables=tables)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to list tables: {e}")


# ============================================================================
# Domain CRUD
# ============================================================================


@router.get("", response_model=DomainListResponse)
def list_domains(
    scope: str = Query("all", description="Scope: all, my, public"),
    catalog: Optional[str] = Query(None, description="Filter by catalog"),
    status: Optional[str] = Query(None, description="Filter by status"),
    visibility: Optional[str] = Query(None, description="Filter by visibility"),
    search: Optional[str] = Query(None, description="Search in name/description"),
    page: int = Query(1, ge=1, description="Page number"),
    limit: int = Query(20, ge=1, le=100, description="Results per page"),
    sort_by: str = Query("updated", description="Sort by: updated, created, name"),
    sort_order: str = Query("desc", description="Sort order: asc, desc"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """List domains with filters."""
    repo = get_repository()

    filters = DomainListFilters(
        scope=scope,
        catalog=catalog,
        status=DomainStatus(status) if status else None,
        visibility=DomainVisibility(visibility) if visibility else None,
        search=search,
        page=page,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
    )

    return repo.list_domains(filters, user.id)


@router.post("", response_model=Domain, status_code=201)
def create_domain(
    domain: DomainCreate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Create a new domain."""
    repo = get_repository()

    # Validate group visibility
    if domain.visibility == DomainVisibility.GROUP:
        if not domain.group_ids or len(domain.group_ids) == 0:
            raise HTTPException(
                status_code=400,
                detail="At least one group_id required when visibility is 'group'",
            )

    try:
        result = repo.create_domain(domain, user.id)
        logger.info(f"Domain created successfully: {result.id}")
        return result
    except Exception as e:
        import traceback
        logger.error(f"Domain creation error: {e}")
        logger.error(traceback.format_exc())
        if "unique" in str(e).lower() or "duplicate" in str(e).lower():
            raise HTTPException(
                status_code=409,
                detail=f"Domain with namespace '{domain.namespace}' already exists in catalog '{domain.catalog}'",
            )
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{domain_id}", response_model=Domain)
def get_domain(
    domain_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Get a domain by ID."""
    repo = get_repository()
    domain = repo.get_domain(domain_id, user.id)

    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")

    return domain


@router.put("/{domain_id}", response_model=Domain)
def update_domain(
    domain_id: UUID,
    update: DomainUpdate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Update a domain (owner only)."""
    repo = get_repository()

    # Validate group visibility
    if update.visibility == DomainVisibility.GROUP:
        if not update.group_ids or len(update.group_ids) == 0:
            raise HTTPException(
                status_code=400,
                detail="At least one group_id required when visibility is 'group'",
            )

    domain = repo.update_domain(domain_id, update, user.id)
    if not domain:
        raise HTTPException(
            status_code=404,
            detail=f"Domain not found or you don't have permission: {domain_id}",
        )

    return domain


@router.delete("/{domain_id}")
def delete_domain(
    domain_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Delete a domain (owner only)."""
    repo = get_repository()

    if not repo.delete_domain(domain_id, user.id):
        raise HTTPException(
            status_code=404,
            detail=f"Domain not found or you don't have permission: {domain_id}",
        )

    return {"success": True, "message": f"Domain {domain_id} deleted"}


# ============================================================================
# Entity CRUD
# ============================================================================


@router.get("/{domain_id}/entities", response_model=list[Entity])
def list_entities(
    domain_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """List all entities in a domain."""
    repo = get_repository()

    # Verify domain access
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")

    return repo.list_entities(domain_id)


@router.post("/{domain_id}/entities", response_model=Entity, status_code=201)
def create_entity(
    domain_id: UUID,
    entity: EntityCreate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Create a new entity in a domain."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can create entities")

    try:
        return repo.create_entity(domain_id, entity)
    except Exception as e:
        if "unique" in str(e).lower() or "duplicate" in str(e).lower():
            raise HTTPException(
                status_code=409,
                detail=f"Entity '{entity.name}' already exists in this domain",
            )
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{domain_id}/entities/{entity_id}", response_model=Entity)
def get_entity(
    domain_id: UUID,
    entity_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Get an entity by ID."""
    repo = get_repository()

    # Verify domain access
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")

    entity = repo.get_entity(entity_id)
    if not entity or entity.domain_id != domain_id:
        raise HTTPException(status_code=404, detail=f"Entity not found: {entity_id}")

    return entity


@router.put("/{domain_id}/entities/{entity_id}", response_model=Entity)
def update_entity(
    domain_id: UUID,
    entity_id: UUID,
    update: EntityUpdate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Update an entity."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can update entities")

    entity = repo.update_entity(entity_id, update)
    if not entity:
        raise HTTPException(status_code=404, detail=f"Entity not found: {entity_id}")

    return entity


@router.patch("/{domain_id}/entities/{entity_id}/position")
def update_entity_position(
    domain_id: UUID,
    entity_id: UUID,
    position: EntityPositionUpdate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Update entity canvas position."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can move entities")

    if not repo.update_entity_position(entity_id, position.position_x, position.position_y):
        raise HTTPException(status_code=404, detail=f"Entity not found: {entity_id}")

    return {"success": True}


@router.delete("/{domain_id}/entities/{entity_id}")
def delete_entity(
    domain_id: UUID,
    entity_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Delete an entity."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can delete entities")

    if not repo.delete_entity(entity_id):
        raise HTTPException(status_code=404, detail=f"Entity not found: {entity_id}")

    return {"success": True, "message": f"Entity {entity_id} deleted"}


# ============================================================================
# Table Links
# ============================================================================


@router.get("/{domain_id}/entities/{entity_id}/tables", response_model=list[TableLink])
def list_table_links(
    domain_id: UUID,
    entity_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """List all table links for an entity."""
    repo = get_repository()

    # Verify domain access
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")

    return repo.list_table_links(entity_id)


@router.post("/{domain_id}/entities/{entity_id}/tables", response_model=TableLink, status_code=201)
def create_table_link(
    domain_id: UUID,
    entity_id: UUID,
    link: TableLinkCreate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Link a table to an entity."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can link tables")

    # Validate table is from the domain's catalog
    table_catalog = link.table_identifier.split(".")[0]
    if table_catalog != domain.catalog:
        raise HTTPException(
            status_code=400,
            detail=f"Table must be from catalog '{domain.catalog}', got '{table_catalog}'",
        )

    try:
        return repo.create_table_link(entity_id, link)
    except Exception as e:
        if "unique" in str(e).lower() or "duplicate" in str(e).lower():
            raise HTTPException(
                status_code=409,
                detail=f"Alias '{link.alias}' already exists for this entity",
            )
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/{domain_id}/entities/{entity_id}/tables/{link_id}", response_model=TableLink)
def update_table_link(
    domain_id: UUID,
    entity_id: UUID,
    link_id: UUID,
    update: TableLinkUpdate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Update a table link."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can update table links")

    link = repo.update_table_link(link_id, update)
    if not link:
        raise HTTPException(status_code=404, detail=f"Table link not found: {link_id}")

    return link


@router.delete("/{domain_id}/entities/{entity_id}/tables/{link_id}")
def delete_table_link(
    domain_id: UUID,
    entity_id: UUID,
    link_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Delete a table link."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can delete table links")

    if not repo.delete_table_link(link_id):
        raise HTTPException(status_code=404, detail=f"Table link not found: {link_id}")

    return {"success": True, "message": f"Table link {link_id} deleted"}


# ============================================================================
# Relationships
# ============================================================================


@router.get("/{domain_id}/entities/{entity_id}/relationships", response_model=list[Relationship])
def list_relationships(
    domain_id: UUID,
    entity_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """List all relationships for an entity."""
    repo = get_repository()

    # Verify domain access
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")

    return repo.list_relationships(entity_id)


@router.post("/{domain_id}/entities/{entity_id}/relationships", response_model=Relationship, status_code=201)
def create_relationship(
    domain_id: UUID,
    entity_id: UUID,
    rel: RelationshipCreate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Create a relationship between table links."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can create relationships")

    # Validate column count matches
    if len(rel.source_columns) != len(rel.target_columns):
        raise HTTPException(
            status_code=400,
            detail="Source and target column counts must match",
        )

    return repo.create_relationship(entity_id, rel)


@router.put("/{domain_id}/entities/{entity_id}/relationships/{rel_id}", response_model=Relationship)
def update_relationship(
    domain_id: UUID,
    entity_id: UUID,
    rel_id: UUID,
    update: RelationshipUpdate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Update a relationship."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can update relationships")

    rel = repo.update_relationship(rel_id, update)
    if not rel:
        raise HTTPException(status_code=404, detail=f"Relationship not found: {rel_id}")

    return rel


@router.delete("/{domain_id}/entities/{entity_id}/relationships/{rel_id}")
def delete_relationship(
    domain_id: UUID,
    entity_id: UUID,
    rel_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Delete a relationship."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can delete relationships")

    if not repo.delete_relationship(rel_id):
        raise HTTPException(status_code=404, detail=f"Relationship not found: {rel_id}")

    return {"success": True, "message": f"Relationship {rel_id} deleted"}


@router.get("/{domain_id}/entities/{entity_id}/relationships/suggest", response_model=list[RelationshipSuggestion])
def suggest_relationships(
    domain_id: UUID,
    entity_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Get relationship suggestions based on column matching."""
    repo = get_repository()

    # Verify domain access
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")

    return repo.suggest_relationships(entity_id)


# ============================================================================
# Fields
# ============================================================================


@router.get("/{domain_id}/entities/{entity_id}/fields", response_model=list[FieldModel])
def list_fields(
    domain_id: UUID,
    entity_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """List all fields for an entity."""
    repo = get_repository()

    # Verify domain access
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")

    return repo.list_fields(entity_id)


@router.post("/{domain_id}/entities/{entity_id}/fields", response_model=FieldModel, status_code=201)
def create_field(
    domain_id: UUID,
    entity_id: UUID,
    field: FieldCreate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Add a field to an entity."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can add fields")

    try:
        return repo.create_field(entity_id, field)
    except Exception as e:
        if "unique" in str(e).lower() or "duplicate" in str(e).lower():
            raise HTTPException(
                status_code=409,
                detail=f"Field '{field.name}' already exists for this entity",
            )
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/{domain_id}/entities/{entity_id}/fields/{field_id}", response_model=FieldModel)
def update_field(
    domain_id: UUID,
    entity_id: UUID,
    field_id: UUID,
    update: FieldUpdate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Update a field."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can update fields")

    field = repo.update_field(field_id, update)
    if not field:
        raise HTTPException(status_code=404, detail=f"Field not found: {field_id}")

    return field


@router.delete("/{domain_id}/entities/{entity_id}/fields/{field_id}")
def delete_field(
    domain_id: UUID,
    entity_id: UUID,
    field_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Delete a field."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can delete fields")

    if not repo.delete_field(field_id):
        raise HTTPException(status_code=404, detail=f"Field not found: {field_id}")

    return {"success": True, "message": f"Field {field_id} deleted"}


@router.patch("/{domain_id}/entities/{entity_id}/fields/reorder", response_model=list[FieldModel])
def reorder_fields(
    domain_id: UUID,
    entity_id: UUID,
    reorder: FieldReorder,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Reorder fields."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can reorder fields")

    return repo.reorder_fields(entity_id, reorder.field_ids)


@router.post("/{domain_id}/entities/{entity_id}/fields/import-all", response_model=list[FieldModel])
def import_all_fields(
    domain_id: UUID,
    entity_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Import all columns from linked tables as fields."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can import fields")

    from core.catalog import Catalog

    catalog = Catalog()
    table_links = repo.list_table_links(entity_id)
    existing_fields = {f.source_column: f for f in repo.list_fields(entity_id)}

    imported_fields = []
    sort_order = len(existing_fields)

    for tl in table_links:
        try:
            table = catalog.get_table(tl.table_identifier)
            schema = table.schema()

            for field in schema.fields:
                field_name = f"{tl.alias}_{field.name}"

                # Skip if already exists
                if field_name in existing_fields:
                    continue

                new_field = FieldCreate(
                    name=field_name,
                    display_name=field.name.replace("_", " ").title(),
                    source_table_id=tl.id,
                    source_column=field.name,
                    data_type=str(field.field_type),
                    is_dimension=True,  # Default to dimension
                    is_visible=True,
                    sort_order=sort_order,
                )
                created = repo.create_field(entity_id, new_field)
                imported_fields.append(created)
                sort_order += 1
        except Exception as e:
            # Log but continue with other tables
            logger.warning(f"Failed to import fields from {tl.table_identifier}: {e}")

    return imported_fields


# ============================================================================
# Metrics
# ============================================================================


@router.get("/{domain_id}/entities/{entity_id}/metrics", response_model=list[Metric])
def list_metrics(
    domain_id: UUID,
    entity_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """List all metrics for an entity."""
    repo = get_repository()

    # Verify domain access
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")

    return repo.list_metrics(entity_id)


@router.post("/{domain_id}/entities/{entity_id}/metrics", response_model=Metric, status_code=201)
def create_metric(
    domain_id: UUID,
    entity_id: UUID,
    metric: MetricCreate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Create a metric."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can create metrics")

    # Validate expression
    table_links = repo.list_table_links(entity_id)
    metrics = repo.list_metrics(entity_id)
    validation = validate_metric_expression(metric.expression, table_links, metrics, metric.name)

    if not validation.valid:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid metric expression: {', '.join(validation.errors)}",
        )

    try:
        return repo.create_metric(entity_id, metric)
    except Exception as e:
        if "unique" in str(e).lower() or "duplicate" in str(e).lower():
            raise HTTPException(
                status_code=409,
                detail=f"Metric '{metric.name}' already exists for this entity",
            )
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{domain_id}/entities/{entity_id}/metrics/validate", response_model=MetricValidationResult)
def validate_metric(
    domain_id: UUID,
    entity_id: UUID,
    expression: str = Query(..., description="Metric expression to validate"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Validate a metric expression."""
    repo = get_repository()
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    table_links = repo.list_table_links(entity_id)
    metrics = repo.list_metrics(entity_id)
    return validate_metric_expression(expression, table_links, metrics)


@router.get("/{domain_id}/entities/{entity_id}/metrics/{metric_id}", response_model=Metric)
def get_metric(
    domain_id: UUID,
    entity_id: UUID,
    metric_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Get a metric by ID."""
    repo = get_repository()

    # Verify domain access
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")

    metric = repo.get_metric(metric_id)
    if not metric or metric.entity_id != entity_id:
        raise HTTPException(status_code=404, detail=f"Metric not found: {metric_id}")

    return metric


@router.put("/{domain_id}/entities/{entity_id}/metrics/{metric_id}", response_model=Metric)
def update_metric(
    domain_id: UUID,
    entity_id: UUID,
    metric_id: UUID,
    update: MetricUpdate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Update a metric."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can update metrics")

    # Validate new expression if provided
    if update.expression:
        table_links = repo.list_table_links(entity_id)
        metrics = repo.list_metrics(entity_id)
        current_metric = repo.get_metric(metric_id)
        if current_metric:
            validation = validate_metric_expression(
                update.expression, table_links, metrics, current_metric.name
            )
            if not validation.valid:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid metric expression: {', '.join(validation.errors)}",
                )

    metric = repo.update_metric(metric_id, update)
    if not metric:
        raise HTTPException(status_code=404, detail=f"Metric not found: {metric_id}")

    return metric


@router.delete("/{domain_id}/entities/{entity_id}/metrics/{metric_id}")
def delete_metric(
    domain_id: UUID,
    entity_id: UUID,
    metric_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Delete a metric."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can delete metrics")

    if not repo.delete_metric(metric_id):
        raise HTTPException(status_code=404, detail=f"Metric not found: {metric_id}")

    return {"success": True, "message": f"Metric {metric_id} deleted"}


# ============================================================================
# SQL Preview & Publishing
# ============================================================================


@router.get("/{domain_id}/entities/{entity_id}/preview-sql", response_model=GeneratedSql)
def preview_entity_sql(
    domain_id: UUID,
    entity_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Preview the generated SQL for an entity."""
    repo = get_repository()

    # Verify domain access
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")

    entity = repo.get_entity(entity_id)
    if not entity or entity.domain_id != domain_id:
        raise HTTPException(status_code=404, detail=f"Entity not found: {entity_id}")

    table_links = repo.list_table_links(entity_id)
    relationships = repo.list_relationships(entity_id)
    fields = repo.list_fields(entity_id)
    metrics = repo.list_metrics(entity_id)

    return generate_entity_sql(
        entity=entity,
        table_links=table_links,
        relationships=relationships,
        fields=fields,
        metrics=metrics,
        catalog=domain.catalog,
        namespace=domain.namespace,
    )


@router.post("/{domain_id}/publish", response_model=PublishResult)
def publish_domain(
    domain_id: UUID,
    request: PublishRequest,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Publish a domain by generating views for all entities."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can publish")

    views_created = []
    views_updated = []
    errors = []

    entities = repo.list_entities(domain_id)

    for entity in entities:
        try:
            table_links = repo.list_table_links(entity.id)
            relationships = repo.list_relationships(entity.id)
            fields = repo.list_fields(entity.id)
            metrics = repo.list_metrics(entity.id)

            generated = generate_entity_sql(
                entity=entity,
                table_links=table_links,
                relationships=relationships,
                fields=fields,
                metrics=metrics,
                catalog=domain.catalog,
                namespace=domain.namespace,
            )

            # Save generated view record in domain_generated_views table
            repo.save_generated_view(
                domain_id=domain_id,
                entity_id=entity.id,
                view_identifier=generated.view_identifier,
                sql=generated.sql,
                schema=generated.schema_,
                version=domain.version + 1,
            )

            # Create or update actual Iceberg view using Views module
            views_repo = get_views_repository()

            # Check if view already exists
            existing_view = views_repo.get_view_by_identifier(
                catalog=domain.catalog,
                namespace=domain.namespace,
                name=entity.name,
                user_id=user.id,
            )

            # Map domain visibility to view visibility
            view_visibility = ViewVisibility.PRIVATE
            if domain.visibility == DomainVisibility.PUBLIC:
                view_visibility = ViewVisibility.PUBLIC
            elif domain.visibility == DomainVisibility.GROUP:
                view_visibility = ViewVisibility.GROUP

            if existing_view:
                # Update existing view
                view_update = ViewUpdate(
                    sql=generated.sql,
                    description=f"Generated from domain entity: {entity.display_name}",
                    change_reason=request.change_reason or f"Published from domain v{domain.version + 1}",
                )
                views_repo.update_view(existing_view.id, view_update, user.id)
                views_updated.append(generated.view_identifier)
                logger.info(f"Updated view: {generated.view_identifier}")
            else:
                # Create new view
                view_create = ViewCreate(
                    name=entity.name,
                    catalog=domain.catalog,
                    namespace=domain.namespace,
                    sql=generated.sql,
                    description=f"Generated from domain entity: {entity.display_name}",
                    visibility=view_visibility,
                    tags=["domain-generated", f"domain-{domain.name.replace('_', '-')}"],
                )
                views_repo.create_view(view_create, user.id)
                views_created.append(generated.view_identifier)
                logger.info(f"Created view: {generated.view_identifier}")

        except Exception as e:
            logger.error(f"Failed to publish entity {entity.name}: {e}")
            errors.append(f"Entity {entity.name}: {str(e)}")

    # Update domain version and status only if successful
    from models.domain_modeling import DomainUpdate, DomainStatus

    if len(errors) == 0:
        repo.update_domain(
            domain_id,
            DomainUpdate(status=DomainStatus.PUBLISHED),
            user.id,
        )
        logger.info(f"Domain {domain_id} published successfully with {len(views_created)} new views and {len(views_updated)} updated views")
    else:
        logger.warning(f"Domain {domain_id} publish had {len(errors)} errors, keeping current status")

    return PublishResult(
        success=len(errors) == 0,
        domain_id=domain_id,
        version=domain.version + 1 if len(errors) == 0 else domain.version,
        views_created=views_created,
        views_updated=views_updated,
        errors=errors,
    )


@router.get("/{domain_id}/versions", response_model=DomainVersionHistory)
def get_version_history(
    domain_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Get version history for a domain."""
    repo = get_repository()

    # Verify domain access
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")

    return repo.get_version_history(domain_id)


@router.post("/{domain_id}/rollback/{version}")
def rollback_domain(
    domain_id: UUID,
    version: int,
    request: RollbackRequest,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Rollback a domain to a previous version."""
    repo = get_repository()

    # Verify domain ownership
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")
    if domain.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the domain owner can rollback")

    # Validate target version
    if version >= domain.version:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot rollback to version {version}. Current version is {domain.version}. "
            "Target must be a previous version.",
        )
    if version < 1:
        raise HTTPException(status_code=400, detail="Version must be at least 1")

    snapshot = repo.get_version_snapshot(domain_id, version)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"Version {version} not found")

    # Restore domain from snapshot
    try:
        repo.restore_from_snapshot(
            domain_id=domain_id,
            snapshot=snapshot,
            user_id=user.id,
            reason=request.reason or f"Rolled back to version {version}",
        )
        logger.info(f"Domain {domain_id} rolled back to version {version} by user {user.id}")
    except Exception as e:
        logger.error(f"Failed to rollback domain {domain_id}: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to rollback: {str(e)}",
        )

    # Re-fetch domain to get updated version
    updated_domain = repo.get_domain(domain_id, user.id)
    new_version = updated_domain.version if updated_domain else domain.version + 1

    return {
        "success": True,
        "message": f"Rolled back to version {version}",
        "new_version": new_version,
    }


# ============================================================================
# Export/Import
# ============================================================================


@router.get("/{domain_id}/export", response_model=DomainExport)
def export_domain(
    domain_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Export a domain as JSON."""
    repo = get_repository()

    # Verify domain access
    domain = repo.get_domain(domain_id, user.id)
    if not domain:
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain_id}")

    export = repo.export_domain(domain_id)
    if not export:
        raise HTTPException(status_code=500, detail="Failed to export domain")

    return export


@router.post("/import", response_model=Domain, status_code=201)
def import_domain(
    data: DomainExport,
    target_catalog: Optional[str] = Query(None, description="Override catalog"),
    target_namespace: Optional[str] = Query(None, description="Override namespace"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_domain_modeling_enabled),
):
    """Import a domain from JSON."""
    repo = get_repository()

    catalog = target_catalog or data.catalog
    namespace = target_namespace or data.namespace

    # Create domain
    domain_create = DomainCreate(
        name=data.name,
        namespace=namespace,
        display_name=data.display_name,
        description=data.description,
        catalog=catalog,
        visibility=data.visibility,
    )

    try:
        domain = repo.create_domain(domain_create, user.id)
    except Exception as e:
        if "unique" in str(e).lower() or "duplicate" in str(e).lower():
            raise HTTPException(
                status_code=409,
                detail=f"Domain with namespace '{namespace}' already exists in catalog '{catalog}'",
            )
        raise HTTPException(status_code=500, detail=str(e))

    # Import entities
    for entity_export in data.entities:
        try:
            entity_create = EntityCreate(
                name=entity_export.name,
                display_name=entity_export.display_name,
                description=entity_export.description,
                icon=entity_export.icon,
                color=entity_export.color,
                position_x=entity_export.position_x,
                position_y=entity_export.position_y,
            )
            entity = repo.create_entity(domain.id, entity_create)

            # Import table links
            old_to_new_link_ids = {}
            for tl_data in entity_export.table_links:
                # Update table identifier catalog if different
                table_id = tl_data["table_identifier"]
                if target_catalog and not table_id.startswith(target_catalog):
                    parts = table_id.split(".")
                    parts[0] = target_catalog
                    table_id = ".".join(parts)

                link_create = TableLinkCreate(
                    table_identifier=table_id,
                    alias=tl_data["alias"],
                    role=tl_data["role"],
                    primary_key=tl_data.get("primary_key", []),
                    position_x=tl_data.get("position_x", 0),
                    position_y=tl_data.get("position_y", 0),
                )
                link = repo.create_table_link(entity.id, link_create)
                old_to_new_link_ids[tl_data["id"]] = link.id

            # Import relationships (with remapped IDs)
            for rel_data in entity_export.relationships:
                source_id = old_to_new_link_ids.get(rel_data["source_table_id"])
                target_id = old_to_new_link_ids.get(rel_data["target_table_id"])
                if source_id and target_id:
                    rel_create = RelationshipCreate(
                        source_table_id=source_id,
                        target_table_id=target_id,
                        source_columns=rel_data["source_columns"],
                        target_columns=rel_data["target_columns"],
                        join_type=rel_data["join_type"],
                        cardinality=rel_data["cardinality"],
                    )
                    repo.create_relationship(entity.id, rel_create)

            # Import fields (with remapped source_table_id)
            for field_data in entity_export.fields:
                source_id = old_to_new_link_ids.get(field_data["source_table_id"])
                if source_id:
                    field_create = FieldCreate(
                        name=field_data["name"],
                        display_name=field_data["display_name"],
                        description=field_data.get("description"),
                        source_table_id=source_id,
                        source_column=field_data["source_column"],
                        data_type=field_data["data_type"],
                        is_dimension=field_data.get("is_dimension", False),
                        is_visible=field_data.get("is_visible", True),
                        format=field_data.get("format"),
                        sort_order=field_data.get("sort_order", 0),
                    )
                    repo.create_field(entity.id, field_create)

            # Import metrics
            for metric_data in entity_export.metrics:
                metric_create = MetricCreate(
                    name=metric_data["name"],
                    display_name=metric_data["display_name"],
                    description=metric_data.get("description"),
                    expression=metric_data["expression"],
                    data_type=metric_data.get("data_type", "double"),
                    format=metric_data.get("format"),
                    aggregation=metric_data.get("aggregation", "sum"),
                    is_additive=metric_data.get("is_additive", True),
                    filters=metric_data.get("filters"),
                    sort_order=metric_data.get("sort_order", 0),
                )
                repo.create_metric(entity.id, metric_create)

        except Exception as e:
            # Log but continue with other entities
            logger.warning(f"Failed to import entity {entity_export.name}: {e}")

    return repo.get_domain(domain.id, user.id)


# Add logger import at top
import logging
logger = logging.getLogger(__name__)
