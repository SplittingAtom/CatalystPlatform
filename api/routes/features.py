"""Feature Store registry API (P1): entities + feature views.

Spec: "Feature Store — Offline Registry over Iceberg Tables" (3f95f4fa v0.2).
CRUD over the Postgres registry with correctness-only hard errors and loud
warnings (D2/D3), Neutron property projection on every view mutation
(CAT-134), and Event Hub events (CAT-135). Training-dataset endpoints are P2.

RBAC: module "features"; a feature view additionally requires read access to
its underlying table (Shield data policies), checked at registration and on
freshness reads.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Any, Optional

import psycopg2
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pyiceberg.exceptions import CommitFailedException

from api.middleware.permissions import require_access
from config.settings import get_app_db_uri
from core import event_types
from core.event_publishers import publish_feature_event
from core.feature_column_bounds import column_bounds, to_datetime
from core.feature_projection import (
    build_projection_properties,
    clear_feature_view_projection,
    project_feature_view,
)
from core.feature_validation import FeatureValidationError, validate_feature_view
from core.features_repository import FeaturesRepository
from models.auth import AccessLevel, CurrentUser
from models.features import (
    Entity,
    EntityCreate,
    EntityDetail,
    EntityListResponse,
    FeatureColumn,
    FeatureFreshness,
    FeatureView,
    FeatureViewCreate,
    FeatureViewDetail,
    FeatureViewListResponse,
    FeatureViewMutationResponse,
    FeatureViewSummary,
    FeatureViewUpdate,
    TableBadge,
    TableBadgeResponse,
    TableRef,
    ValidationWarning,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/features", tags=["Features"])

_repository: Optional[FeaturesRepository] = None
_catalog = None


def set_catalog(catalog) -> None:
    """Receive the shared Catalog instance from api.main."""
    global _catalog
    _catalog = catalog


def get_catalog():
    if _catalog is None:
        raise HTTPException(status_code=500, detail="Catalog not initialized")
    return _catalog


def get_repository() -> FeaturesRepository:
    global _repository
    if _repository is None:
        connection_string = get_app_db_uri()
        if not connection_string:
            raise HTTPException(status_code=500, detail="Application database not configured")
        _repository = FeaturesRepository(connection_string)
    return _repository


def _check_table_read_access(table_identifier: str, request: Request) -> None:
    """Enforce Shield data policies on the underlying table (fail-closed)."""
    from api.routes.query import _check_table_policies_with_masking

    try:
        _check_table_policies_with_masking(table_identifier, request)
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))


def _row_to_view(row: dict[str, Any]) -> FeatureView:
    return FeatureView(
        id=row["id"],
        name=row["name"],
        entity=row["entity"],
        entity_id=row["entity_id"],
        key_columns=row["key_columns"],
        table=TableRef(namespace=row["table_namespace"], name=row["table_name"]),
        event_time_column=row["event_time_column"],
        feature_columns=[FeatureColumn(**c) for c in row["feature_columns"]],
        ttl_seconds=row["ttl_seconds"],
        description=row["description"],
        owner=row["owner"],
        tags=row["tags"],
        online_enabled=row["online_enabled"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_summary(row: dict[str, Any]) -> FeatureViewSummary:
    return FeatureViewSummary(
        id=row["id"],
        name=row["name"],
        entity=row["entity"],
        table=TableRef(namespace=row["table_namespace"], name=row["table_name"]),
        event_time_column=row["event_time_column"],
        feature_column_names=[c["name"] for c in row["feature_columns"]],
        ttl_seconds=row["ttl_seconds"],
        owner=row["owner"],
    )


def _project(row: dict[str, Any]) -> Optional[ValidationWarning]:
    """Project registry state onto the table; a failure is a warning, not a
    rollback — the registry stays the source of truth and the projection can
    be repaired by the next update."""
    table_identifier = f"{row['table_namespace']}.{row['table_name']}"
    props = build_projection_properties(
        view_name=row["name"],
        entity_name=row["entity"],
        key_columns=row["key_columns"],
        event_time_column=row["event_time_column"],
        ttl_seconds=row["ttl_seconds"],
        feature_column_names=[c["name"] for c in row["feature_columns"]],
    )
    try:
        project_feature_view(get_catalog(), table_identifier, props)
        return None
    except CommitFailedException as e:
        logger.error("Projection commit conflict on %s: %s", table_identifier, e)
        return ValidationWarning(
            code="projection_conflict",
            message=f"Table-property projection hit a commit conflict: {e}",
        )
    except Exception as e:
        logger.error("Projection failed on %s: %s", table_identifier, e)
        return ValidationWarning(
            code="projection_failed",
            message=f"Table-property projection failed: {e}",
        )


def _split_table_param(table: str) -> tuple[str, str]:
    parts = table.split(".")
    if len(parts) < 2:
        raise HTTPException(
            status_code=400,
            detail="table must be a dotted identifier, e.g. catalog.namespace.table",
        )
    return ".".join(parts[:-1]), parts[-1]


# ============================================================================
# Entities
# ============================================================================


@router.post("/entities", response_model=Entity, status_code=201)
def create_entity(
    body: EntityCreate,
    user: CurrentUser = Depends(require_access("features", AccessLevel.CONTRIBUTOR)),
) -> Entity:
    repo = get_repository()
    try:
        row = repo.create_entity(
            name=body.name,
            description=body.description,
            key_columns=body.key_columns,
            created_by=user.email,
        )
    except psycopg2.errors.UniqueViolation:
        raise HTTPException(status_code=409, detail=f"entity '{body.name}' already exists")
    publish_feature_event(
        event_type=event_types.FEATURE_ENTITY_CREATED,
        subject_type="feature_entity",
        subject_identifier=body.name,
        user_id=str(user.id),
        user_email=user.email,
        data={"key_columns": body.key_columns},
    )
    return Entity(**row)


# Perf cycle 5: opening the Features tab (entity list fetch) proactively
# warms the candidate-scan cache for every entity in the background, so the
# user's first click finds candidates already cached. Cooldown-guarded;
# _candidate_tables itself skips entries whose cache is still fresh.
_CANDIDATE_WARM_COOLDOWN_SECONDS = float(
    os.getenv("FEATURE_CANDIDATE_WARM_COOLDOWN_SECONDS", "60")
)
_warm_state = {"at": 0.0}
_warm_lock = None  # created lazily to keep import side effects nil


def _warm_candidate_caches() -> None:
    try:
        repo = get_repository()
        for entity in repo.list_entities():
            views = repo.list_views(entity=entity["name"])
            registered = {
                f"{v['table_namespace']}.{v['table_name']}" for v in views
            }
            _candidate_tables(entity["key_columns"], registered)
    except Exception as e:  # warm-up must never surface to users
        logger.warning("Candidate cache warm-up failed: %s", e)


def _maybe_start_candidate_warmup() -> None:
    import threading
    import time as time_module

    global _warm_lock
    if _warm_lock is None:
        _warm_lock = threading.Lock()
    with _warm_lock:
        if time_module.monotonic() - _warm_state["at"] < _CANDIDATE_WARM_COOLDOWN_SECONDS:
            return
        _warm_state["at"] = time_module.monotonic()
    threading.Thread(
        target=_warm_candidate_caches, daemon=True, name="fv_candidate_warm"
    ).start()


@router.get("/entities", response_model=EntityListResponse)
def list_entities(
    user: CurrentUser = Depends(require_access("features", AccessLevel.READER)),
) -> EntityListResponse:
    rows = get_repository().list_entities()
    _maybe_start_candidate_warmup()
    return EntityListResponse(entities=[Entity(**r) for r in rows], total=len(rows))


@router.get("/entities/{name}", response_model=EntityDetail)
def get_entity(
    name: str,
    include_candidates: bool = Query(
        default=False,
        description="Scan the catalog for unregistered tables sharing every "
        "key column (entity page 'register?' hints)",
    ),
    user: CurrentUser = Depends(require_access("features", AccessLevel.READER)),
) -> EntityDetail:
    repo = get_repository()
    bundle = repo.get_entity_detail(name)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"entity '{name}' not found")
    row, views, datasets = bundle["entity"], bundle["views"], bundle["datasets"]
    candidates: list[str] = []
    truncated = False
    if include_candidates:
        registered = {
            f"{v['table_namespace']}.{v['table_name']}" for v in views
        }
        candidates, truncated = _candidate_tables(row["key_columns"], registered)
    return EntityDetail(
        **row,
        feature_views=[_row_to_summary(v) for v in views],
        training_datasets=datasets,
        candidate_tables=candidates,
        candidate_scan_truncated=truncated,
    )


# CAT-147: the scan is time-boxed and parallelized — a full-catalog serial
# cold sweep blew the 30s gateway timeout (C0-F4 failure class).
_CANDIDATE_SCAN_BUDGET_SECONDS = float(os.getenv("FEATURE_CANDIDATE_SCAN_SECONDS", "10"))
_CANDIDATE_SCAN_WORKERS = 8

# Result cache for the scan (perf cycle 3): keyed by (key columns,
# registered tables), so registering/unregistering a view naturally misses.
# Complete scans live for the full TTL; truncated ones only briefly, so a
# cold-cache partial result is retried soon instead of pinned for minutes.
_CANDIDATE_CACHE_TTL_SECONDS = float(os.getenv("FEATURE_CANDIDATE_CACHE_SECONDS", "300"))
_CANDIDATE_CACHE_TRUNCATED_TTL_SECONDS = 30.0
_candidate_cache: dict[Any, tuple[list[str], bool, float]] = {}


def _candidate_tables(
    key_columns: list[str], registered: set[str]
) -> tuple[list[str], bool]:
    """Tables whose schema contains every entity key column, minus the
    already-registered ones. Parallel cached loads under a hard time budget;
    returns (candidates, truncated) — partial results with truncated=True
    when the budget ran out. Per-table failures are skipped. Results are
    served from a TTL cache when the inputs are unchanged."""
    import time as time_module
    from concurrent.futures import ThreadPoolExecutor, as_completed

    cache_key = (tuple(sorted(key_columns)), frozenset(registered))
    cached = _candidate_cache.get(cache_key)
    if cached is not None:
        candidates, truncated, stored_at = cached
        ttl = (
            _CANDIDATE_CACHE_TRUNCATED_TTL_SECONDS
            if truncated else _CANDIDATE_CACHE_TTL_SECONDS
        )
        if time_module.monotonic() - stored_at < ttl:
            return list(candidates), truncated

    catalog = get_catalog()
    keys = set(key_columns)
    try:
        identifiers = [
            f"{namespace}.{table_name}"
            for namespace in catalog.list_namespaces()
            for table_name in catalog.list_tables(namespace)
            if f"{namespace}.{table_name}" not in registered
        ]
    except Exception as e:
        logger.warning("Candidate scan could not enumerate tables: %s", e)
        return [], False

    def check(identifier: str) -> Optional[str]:
        try:
            table = catalog.get_table(identifier, use_cache=True)
            field_names = {f.name for f in table.schema().fields}
        except Exception:
            return None
        return identifier if keys <= field_names else None

    deadline = time_module.monotonic() + _CANDIDATE_SCAN_BUDGET_SECONDS
    candidates: list[str] = []
    truncated = False
    with ThreadPoolExecutor(
        max_workers=_CANDIDATE_SCAN_WORKERS, thread_name_prefix="fv_candidates"
    ) as pool:
        futures = {pool.submit(check, identifier) for identifier in identifiers}
        for future in as_completed(futures):
            remaining = deadline - time_module.monotonic()
            if remaining <= 0:
                truncated = True
                for pending in futures:
                    pending.cancel()
                break
            try:
                match = future.result(timeout=max(remaining, 0.1))
            except Exception:
                continue
            if match:
                candidates.append(match)
    result = sorted(candidates)
    _candidate_cache[cache_key] = (result, truncated, time_module.monotonic())
    return result, truncated


@router.delete("/entities/{name}", status_code=204)
def delete_entity(
    name: str,
    user: CurrentUser = Depends(require_access("features", AccessLevel.CONTRIBUTOR)),
) -> None:
    try:
        deleted = get_repository().delete_entity(name)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    if not deleted:
        raise HTTPException(status_code=404, detail=f"entity '{name}' not found")


# ============================================================================
# Feature views (static paths before /{name})
# ============================================================================


@router.get("/badges", response_model=TableBadgeResponse)
def list_table_badges(
    user: CurrentUser = Depends(require_access("features", AccessLevel.READER)),
) -> TableBadgeResponse:
    """Bulk table→(view, entity) map for catalog-listing badges."""
    rows = get_repository().list_table_badges()
    return TableBadgeResponse(
        badges=[
            TableBadge(
                table=f"{r['table_namespace']}.{r['table_name']}",
                view_name=r["view_name"],
                entity_name=r["entity_name"],
            )
            for r in rows
        ]
    )


@router.get("/search", response_model=FeatureViewListResponse)
def search_features(
    q: str = Query(min_length=1, max_length=200),
    user: CurrentUser = Depends(require_access("features", AccessLevel.READER)),
) -> FeatureViewListResponse:
    """Substring search over feature views (name, description, entity,
    columns, tags). MCP ``search_features`` proxies here; semantic search
    joins with roadmap #7 (CAT-145)."""
    rows = get_repository().search_views(q)
    return FeatureViewListResponse(views=[_row_to_summary(r) for r in rows], total=len(rows))


@router.post("/entities/{name}/context")
def entity_context(
    name: str,
    body: dict[str, Any],
    request: Request,
    user: CurrentUser = Depends(require_access("features", AccessLevel.READER)),
) -> dict[str, Any]:
    """Latest in-TTL feature values for one entity key tuple (user story 5,
    MCP ``get_entity_features``). Body: {"keys": {"customer_id": 123}}.

    Values are read with the caller's Shield deny/masks/row filters (M2)."""
    from api.lake_read_gate import require_lake_read
    from api.query_errors import query_http_error
    from core.data_policies.principal import resolver_for_user

    require_lake_read(request)
    from core.feature_context import EntityContextError, get_entity_context

    keys = body.get("keys")
    if not isinstance(keys, dict) or not keys:
        raise HTTPException(status_code=400, detail='body must be {"keys": {column: value}}')
    repo = get_repository()
    for view in repo.list_views(entity=name):
        _check_table_read_access(
            f"{view['table_namespace']}.{view['table_name']}", request
        )
    try:
        return get_entity_context(
            get_catalog(), repo, name, keys, policy_resolver=resolver_for_user(user),
        )
    except EntityContextError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:  # deny -> 403, Shield down -> 503 (fail closed)
        raise query_http_error(e, "entity context") from e


@router.post("/views", response_model=FeatureViewMutationResponse, status_code=201)
def create_view(
    body: FeatureViewCreate,
    request: Request,
    user: CurrentUser = Depends(require_access("features", AccessLevel.CONTRIBUTOR)),
) -> FeatureViewMutationResponse:
    repo = get_repository()
    entity = repo.get_entity(body.entity)
    if entity is None:
        raise HTTPException(status_code=400, detail=f"entity '{body.entity}' does not exist")

    table_identifier = body.table.identifier
    _check_table_read_access(table_identifier, request)

    ttl_seconds = int(body.ttl_days * 86_400) if body.ttl_days else None
    try:
        warnings = validate_feature_view(
            catalog=get_catalog(),
            table_identifier=table_identifier,
            key_columns=entity["key_columns"],
            event_time_column=body.event_time_column,
            feature_columns=body.feature_columns,
            ttl_seconds=ttl_seconds,
        )
    except FeatureValidationError as e:
        raise HTTPException(status_code=400, detail={"errors": e.errors})

    try:
        row = repo.create_view(
            name=body.name,
            entity_id=str(entity["id"]),
            table_namespace=body.table.namespace,
            table_name=body.table.name,
            event_time_column=body.event_time_column,
            feature_columns=[c.model_dump() for c in body.feature_columns],
            ttl_seconds=ttl_seconds,
            description=body.description,
            owner=body.owner,
            tags=body.tags,
        )
    except psycopg2.errors.UniqueViolation:
        raise HTTPException(status_code=409, detail=f"feature view '{body.name}' already exists")

    projection_warning = _project(row)
    if projection_warning:
        warnings.append(projection_warning)

    publish_feature_event(
        event_type=event_types.FEATURE_VIEW_CREATED,
        subject_type="feature_view",
        subject_identifier=body.name,
        user_id=str(user.id),
        user_email=user.email,
        subject_namespace=body.table.namespace,
        data={
            "entity": body.entity,
            "table": table_identifier,
            "event_time_column": body.event_time_column,
            "feature_columns": [c.name for c in body.feature_columns],
            "ttl_seconds": ttl_seconds,
            "warnings": [w.code for w in warnings],
        },
    )
    return FeatureViewMutationResponse(view=_row_to_view(row), warnings=warnings)


@router.get("/views", response_model=FeatureViewListResponse)
def list_views(
    entity: Optional[str] = Query(default=None),
    table: Optional[str] = Query(default=None, description="catalog.namespace.table"),
    user: CurrentUser = Depends(require_access("features", AccessLevel.READER)),
) -> FeatureViewListResponse:
    table_namespace = table_name = None
    if table:
        table_namespace, table_name = _split_table_param(table)
    rows = get_repository().list_views(
        entity=entity, table_namespace=table_namespace, table_name=table_name
    )
    return FeatureViewListResponse(views=[_row_to_summary(r) for r in rows], total=len(rows))


@router.get("/views/{name}", response_model=FeatureViewDetail)
def get_view(
    name: str,
    request: Request,
    include_freshness: bool = Query(default=False),
    user: CurrentUser = Depends(require_access("features", AccessLevel.READER)),
) -> FeatureViewDetail:
    repo = get_repository()
    row = repo.get_view(name)
    if row is None:
        raise HTTPException(status_code=404, detail=f"feature view '{name}' not found")

    detail = FeatureViewDetail(
        **_row_to_view(row).model_dump(),
        used_by_training_datasets=repo.count_training_datasets_using_view(row["id"]),
    )
    if include_freshness:
        detail.freshness = _compute_freshness(row, request)
    return detail


def _compute_freshness(row: dict[str, Any], request: Request) -> FeatureFreshness:
    """max(event_time) from Iceberg column stats — no table scan."""
    table_identifier = f"{row['table_namespace']}.{row['table_name']}"
    _check_table_read_access(table_identifier, request)
    try:
        table = get_catalog().get_table(table_identifier, use_cache=True)
        field_type = table.schema().find_field(row["event_time_column"]).field_type
        _, hi = column_bounds(table, row["event_time_column"])
    except Exception as e:
        logger.warning("Freshness computation failed for %s: %s", table_identifier, e)
        return FeatureFreshness(computed_from="unavailable")

    max_event_time = to_datetime(field_type, hi) if hi is not None else None
    if max_event_time is None:
        return FeatureFreshness()
    age = (datetime.now(timezone.utc) - max_event_time).total_seconds()
    ttl = row["ttl_seconds"]
    return FeatureFreshness(
        max_event_time=max_event_time,
        age_seconds=age,
        within_ttl=(age <= ttl) if ttl else None,
    )


@router.patch("/views/{name}", response_model=FeatureViewMutationResponse)
def update_view(
    name: str,
    body: FeatureViewUpdate,
    request: Request,
    user: CurrentUser = Depends(require_access("features", AccessLevel.CONTRIBUTOR)),
) -> FeatureViewMutationResponse:
    repo = get_repository()
    existing = repo.get_view(name)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"feature view '{name}' not found")

    fields: dict[str, Any] = {}
    changes = body.model_dump(exclude_unset=True)
    if "event_time_column" in changes and changes["event_time_column"]:
        fields["event_time_column"] = changes["event_time_column"]
    if "feature_columns" in changes and changes["feature_columns"] is not None:
        fields["feature_columns"] = [
            c.model_dump() if isinstance(c, FeatureColumn) else c
            for c in body.feature_columns or []
        ]
    if "ttl_days" in changes:
        ttl_days = changes["ttl_days"]
        fields["ttl_seconds"] = int(ttl_days * 86_400) if ttl_days else None
    for key in ("description", "owner", "tags"):
        if key in changes:
            fields[key] = changes[key]

    warnings: list[ValidationWarning] = []
    revalidate = "event_time_column" in fields or "feature_columns" in fields or "ttl_seconds" in fields
    if revalidate:
        table_identifier = f"{existing['table_namespace']}.{existing['table_name']}"
        _check_table_read_access(table_identifier, request)
        try:
            warnings = validate_feature_view(
                catalog=get_catalog(),
                table_identifier=table_identifier,
                key_columns=existing["key_columns"],
                event_time_column=fields.get("event_time_column", existing["event_time_column"]),
                feature_columns=[
                    FeatureColumn(**c)
                    for c in fields.get("feature_columns", existing["feature_columns"])
                ],
                ttl_seconds=fields.get("ttl_seconds", existing["ttl_seconds"]),
            )
        except FeatureValidationError as e:
            raise HTTPException(status_code=400, detail={"errors": e.errors})

    row = repo.update_view(name, fields)
    if row is None:
        raise HTTPException(status_code=404, detail=f"feature view '{name}' not found")

    projection_warning = _project(row)
    if projection_warning:
        warnings.append(projection_warning)

    publish_feature_event(
        event_type=event_types.FEATURE_VIEW_UPDATED,
        subject_type="feature_view",
        subject_identifier=name,
        user_id=str(user.id),
        user_email=user.email,
        subject_namespace=row["table_namespace"],
        data={"updated_fields": sorted(fields.keys()), "warnings": [w.code for w in warnings]},
    )
    return FeatureViewMutationResponse(view=_row_to_view(row), warnings=warnings)


@router.delete("/views/{name}", status_code=204)
def delete_view(
    name: str,
    user: CurrentUser = Depends(require_access("features", AccessLevel.CONTRIBUTOR)),
) -> None:
    row = get_repository().delete_view(name)
    if row is None:
        raise HTTPException(status_code=404, detail=f"feature view '{name}' not found")

    table_identifier = f"{row['table_namespace']}.{row['table_name']}"
    try:
        clear_feature_view_projection(get_catalog(), table_identifier)
    except Exception as e:
        # Registry row is gone; a stale projection is repaired by the next
        # registration or manual property edit. Log loudly.
        logger.error("Failed to clear projection on %s: %s", table_identifier, e)

    publish_feature_event(
        event_type=event_types.FEATURE_VIEW_DELETED,
        subject_type="feature_view",
        subject_identifier=name,
        user_id=str(user.id),
        user_email=user.email,
        subject_namespace=row["table_namespace"],
        data={"table": table_identifier},
    )
