"""Query endpoints with async execution for improved scalability.

All query operations run in a thread pool to prevent blocking the async event loop.
This allows the server to handle more concurrent requests efficiently.
"""

import asyncio
import functools
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from core.catalog import Catalog
from core import event_types
from core.ingestion import ingest_dataframe
from core.metrics import QUERY_EXECUTION_TOTAL
from api.query_routing import (
    AUTO_FLAG,
    DataFusionClient,
    DataFusionError,
    RouteDecision,
    Thresholds,
    decide,
    may_fall_back,
    record_route,
    table_size,
)
from core.query import (
    _extract_table_references,
    count_rows,
    query_column_stats,
    query_sql,
    query_sql_paginated,
    query_table,
    sanitize_for_json,
)
from models import PartitionField, PartitionTransform

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("catalyst.audit.query")

router = APIRouter(prefix="/query", tags=["Query"])


def _is_admin(request: Request) -> bool:
    """Return True if the authenticated user is a super admin."""
    user = getattr(getattr(request, "state", None), "user", None)
    return bool(getattr(user, "is_super_admin", False))


def _enforce_ddl_block(sql: str, request: Request) -> None:
    """Reject anything but one permitted statement (CAT-215).

    Classifies the parsed statement types (not the first word): exactly one
    statement; never COPY/ATTACH/SET/LOAD/...; non-admins only SELECT-class
    statements and EXPLAIN. Admins may run CREATE/INSERT/etc., but writes
    execute only in DuckDB's in-memory session and do NOT persist back to
    Iceberg. Use /ingest/* or /query/ctas for persistent writes.
    """
    from core.sql_guard import ForbiddenStatement, SqlSyntaxError, enforce_statement_policy

    try:
        enforce_statement_policy(sql, is_admin=_is_admin(request))
    except (ForbiddenStatement, SqlSyntaxError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def _require_read_only(sql: str) -> None:
    """400 unless ``sql`` is exactly one SELECT. Applies to admins too."""
    from core.sql_guard import ReadOnlyViolation, require_single_select

    try:
        require_single_select(sql)
    except ReadOnlyViolation as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def _audit_query(request: Request, query_type: str, sql: str, **extra: object) -> None:
    """Log a query execution event for audit purposes."""
    user = getattr(getattr(request, "state", None), "user", None)
    user_email = getattr(user, "email", "anonymous")
    user_id = str(getattr(user, "id", "unknown"))
    client_ip = getattr(request, "client", None)
    ip_addr = client_ip.host if client_ip else "unknown"
    sql_preview = sql[:200] + "..." if len(sql) > 200 else sql
    audit_logger.info(
        "query_audit",
        extra={
            "audit_type": query_type,
            "user_email": user_email,
            "user_id": user_id,
            "client_ip": ip_addr,
            "sql_preview": sql_preview,
            "sql_length": len(sql),
            **extra,
        },
    )

# Query-specific rate limiter (tighter than global; default 20/min, 200/hour per
# user, configurable + per-principal overrides — see api/middleware/query_rate_limit.py)
_query_rate_registry = None


def _get_query_rate_registry():
    global _query_rate_registry
    if _query_rate_registry is None:
        from api.middleware.query_rate_limit import (
            QueryRateLimiterRegistry,
            load_query_rate_config,
        )
        _query_rate_registry = QueryRateLimiterRegistry(load_query_rate_config())
    return _query_rate_registry


def _check_query_rate_limit(request: Request) -> None:
    """Enforce per-user rate limiting on query endpoints.

    Raises HTTPException(429) if the user has exceeded the query rate limit.
    Uses a separate limiter from the global middleware for tighter control.
    """
    user = getattr(getattr(request, "state", None), "user", None)
    user_id = str(user.id) if user is not None and getattr(user, "id", None) else None
    if user_id is not None:
        key = f"query:user:{user_id}"
    else:
        client_ip = getattr(request, "client", None)
        key = f"query:ip:{client_ip.host if client_ip else 'unknown'}"

    limiter = _get_query_rate_registry().limiter_for(user_id)
    allowed, retry_after = limiter.is_allowed(key)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Query rate limit exceeded. Please wait before submitting more queries.",
            headers={"Retry-After": str(retry_after or 60)},
        )


def _get_max_result_rows() -> int:
    """Get the configured maximum result rows from DuckDB config."""
    from config.settings import get_duckdb_config
    return get_duckdb_config().max_result_rows


_catalog: Optional[Catalog] = None

# Thread pool for CPU-bound query operations
# DuckDB and Polars release the GIL internally, so threads work well
_query_executor: Optional[ThreadPoolExecutor] = None


def _get_executor() -> ThreadPoolExecutor:
    """Get or create the query thread pool executor."""
    global _query_executor
    if _query_executor is None:
        max_workers = int(os.getenv("QUERY_THREAD_POOL_SIZE", "4"))
        _query_executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="query_"
        )
    return _query_executor


def shutdown_executor() -> None:
    """Shutdown the query thread pool executor."""
    global _query_executor
    if _query_executor is not None:
        _query_executor.shutdown(wait=True)
        _query_executor = None


def get_catalog() -> Catalog:
    """Get or create the catalog instance."""
    global _catalog
    if _catalog is None:
        _catalog = Catalog()
    return _catalog


def set_catalog(catalog: Catalog) -> None:
    """Set the catalog instance."""
    global _catalog
    _catalog = catalog


def _check_data_policies(sql: str, request: Optional[Request] = None) -> None:
    """Check data policies before query execution.

    Extracts table references from SQL and validates access via Shield.
    No-op if data_policies feature flag is disabled or Shield is unreachable.
    """
    _check_data_policies_with_masking(sql, request)
    # Discard masking/row_filter directives — legacy callers only need access check.
    return None


def _check_data_policies_with_masking(
    sql: str, request: Optional[Request] = None
) -> tuple[list, list]:
    """Check data policies and return masking and row filter directives.

    Extracts table references from SQL, validates access via Shield,
    and returns masking + row filter directives.
    No-op if data_policies feature flag is disabled or Shield is unreachable.

    Returns:
        Tuple of (masking directives, row filter directives).

    Raises:
        PermissionError: If any table access is denied.
    """
    from config.settings import is_feature_enabled

    if not is_feature_enabled("data_policies"):
        return [], []

    if request is None:
        return [], []

    user = getattr(request.state, "user", None)
    if user is None:
        return [], []

    # Extract table references from SQL
    catalog = get_catalog()
    try:
        available_tables: set[str] = set()
        for namespace in catalog.list_namespaces():
            for table_name in catalog.list_tables(namespace):
                available_tables.add(f"{namespace}.{table_name}".lower())

        referenced_tables = _extract_table_references(sql, available_tables)
    except Exception as e:
        logger.warning(f"Could not extract table references for policy check: {e}")
        return [], []

    if not referenced_tables:
        return [], []

    try:
        from core.data_policies.client import get_shield_client

        client = get_shield_client()
        user_groups = [str(g.id) for g in getattr(user, "groups", [])]
        user_email = getattr(user, "email", "") or ""
        user_group_names = [g.name for g in getattr(user, "groups", []) if hasattr(g, "name")]
        logger.debug(f"Shield check: user={user.email} groups={user_groups} tables={referenced_tables}")
        results, masking_directives, row_filter_directives = client.evaluate_with_masking(
            user_id=str(user.id),
            user_groups=user_groups,
            is_super_admin=getattr(user, "is_super_admin", False),
            table_identifiers=list(referenced_tables),
            user_email=user_email,
            user_group_names=user_group_names,
        )

        # Check for denied tables.
        denied = [r for r in results if not r.allowed]
        if denied:
            denied_tables = ", ".join(r.table for r in denied)
            reasons = "; ".join(
                r.denial_reason or f"Access denied to {r.table}" for r in denied
            )
            raise PermissionError(
                f"Access denied to table(s): {denied_tables}. {reasons}"
            )

        return masking_directives, row_filter_directives
    except PermissionError:
        raise
    except Exception as e:
        return _on_shield_failure(e)


def _on_shield_failure(exc: Exception) -> tuple[list, list]:
    """Decide what to do when Shield policy evaluation fails (CAT-118).

    FAIL CLOSED by default: block the query so masking/row-filter policies are
    never silently dropped (returning ``[], []`` here would apply NO masking and
    NO row filters — a data leak). Operators may opt into the legacy fail-open
    behavior via ``SHIELD_FAIL_OPEN=true`` (explicit + logged). Steady-state
    behavior is unchanged — this branch only runs when Shield actually fails.
    """
    from config.settings import is_shield_fail_open

    if is_shield_fail_open():
        logger.warning(
            "Shield policy check failed; SHIELD_FAIL_OPEN=true so the query is "
            "ALLOWED WITHOUT policy enforcement (masking/row filters dropped): %s",
            exc,
        )
        return [], []

    logger.error(
        "Shield policy check failed; failing CLOSED (blocking query to prevent "
        "returning unmasked/unfiltered data): %s",
        exc,
    )
    raise HTTPException(
        status_code=503,
        detail="Data policy engine unavailable — query blocked to prevent "
        "returning unmasked or unfiltered data. Retry shortly.",
    )


def _check_table_policies_with_masking(
    table_identifier: str, request: Optional[Request] = None
) -> tuple[list, list]:
    """Check data policies for one table identifier (catalog.namespace.table).

    Returns:
        Tuple of (masking directives, row filter directives).

    Raises:
        PermissionError: If table access is denied.
    """
    return _evaluate_table_policies([table_identifier], request)


def _evaluate_table_policies(
    table_identifiers: list[str], request: Optional[Request] = None
) -> tuple[list, list]:
    """Evaluate Shield policies for the given tables for the request's user.

    Returns ([], []) when the data_policies flag is off or there is no user.
    Raises PermissionError if any table is denied; Shield failures go through
    _on_shield_failure (fail closed unless SHIELD_FAIL_OPEN).
    """
    from config.settings import is_feature_enabled

    if not table_identifiers or not is_feature_enabled("data_policies") or request is None:
        return [], []

    user = getattr(request.state, "user", None)
    if user is None:
        return [], []

    try:
        from core.data_policies.client import get_shield_client

        client = get_shield_client()
        user_groups = [str(g.id) for g in getattr(user, "groups", [])]
        user_email = getattr(user, "email", "") or ""
        user_group_names = [g.name for g in getattr(user, "groups", []) if hasattr(g, "name")]
        results, masking_directives, row_filter_directives = client.evaluate_with_masking(
            user_id=str(user.id),
            user_groups=user_groups,
            is_super_admin=getattr(user, "is_super_admin", False),
            table_identifiers=list(table_identifiers),
            user_email=user_email,
            user_group_names=user_group_names,
        )

        denied = [r for r in results if not r.allowed]
        if denied:
            denied_tables = ", ".join(r.table for r in denied)
            reasons = "; ".join(
                r.denial_reason or f"Access denied to {r.table}" for r in denied
            )
            raise PermissionError(
                f"Access denied to table(s): {denied_tables}. {reasons}"
            )

        return masking_directives, row_filter_directives
    except PermissionError:
        raise
    except Exception as e:
        return _on_shield_failure(e)


def _policy_resolver(request: Optional[Request]):
    """Build the CAT-216 policy resolver for ``request``'s caller.

    core.query calls it with the exact set of tables it registers (including
    tables reached through Catalyst views) and applies the returned row
    filters and masks at registration. None when policies cannot apply.
    """
    from core.data_policies.enforcement import policies_from_directives

    def resolve(tables: frozenset) -> dict:
        masking, row_filters = _evaluate_table_policies(sorted(tables), request)
        return policies_from_directives(masking, row_filters)

    return resolve


class SQLQueryRequest(BaseModel):
    """Request for SQL query execution."""
    sql: str = Field(..., max_length=100_000)
    engine: Optional[Literal["duckdb", "datafusion", "auto"]] = Field(
        default=None,
        description=(
            "Execution engine (CAT-261). Omitted = DuckDB, or cost-based 'auto' when the "
            "query_auto_routing flag is on. 'auto' sends large-table queries to DataFusion."
        ),
    )
    read_only: bool = Field(
        default=False,
        description=(
            "Accept only a single SELECT statement, for every caller including "
            "admins, and execute without file or network access (CAT-214)."
        ),
    )


class ExplainRequest(BaseModel):
    """Request for SQL EXPLAIN query."""
    sql: str
    analyze: bool = False


class ExplainResponse(BaseModel):
    """Response from SQL EXPLAIN query."""
    plan: str
    execution_time_ms: Optional[float] = None
    analyze: bool


class PaginatedSQLRequest(BaseModel):
    """Request for paginated SQL query execution."""
    sql: str = Field(..., max_length=100_000)
    limit: int = Field(default=100, ge=1, le=10000)
    offset: int = Field(default=0, ge=0)
    sort_column: Optional[str] = Field(default=None, max_length=256)
    sort_direction: Literal["asc", "desc"] = "asc"


class ColumnStatsRequest(BaseModel):
    """Request for column statistics from a SQL query."""
    sql: str = Field(..., max_length=100_000)
    column: str = Field(..., min_length=1, max_length=256)


class QueryRequest(BaseModel):
    """Request for table query with filters."""
    table_identifier: str
    columns: Optional[list[str]] = None
    row_filter: Optional[str] = None
    limit: Optional[int] = None


class PartitionFieldDefinition(BaseModel):
    """Definition for a partition field in CTAS request."""
    source_column: str = Field(..., description="Column name to partition by")
    transform: str = Field(
        default="identity",
        description="Transform type: identity, year, month, day, hour, bucket, truncate",
    )
    transform_arg: Optional[int] = Field(
        default=None,
        description="Argument for bucket(N) or truncate(W) transforms",
    )


class CTASRequest(BaseModel):
    """Create Table As Select request."""
    sql: str = Field(..., description="SQL query to execute")
    target_table: str = Field(
        ...,
        description="Target table identifier (catalog.namespace.table)",
        pattern=r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$",
    )
    mode: Literal["create", "replace", "append"] = Field(
        default="create",
        description="create: new table, replace: overwrite existing, append: add to existing",
    )
    description: Optional[str] = Field(default=None, description="Table description")
    partition_by: list[PartitionFieldDefinition] = Field(
        default_factory=list,
        description="Optional partition specification for new tables",
    )


class CTASResponse(BaseModel):
    """Create Table As Select response."""
    success: bool
    table: str
    rows_written: int
    schema_: list[dict[str, str]] = Field(alias="schema", serialization_alias="schema")
    error: Optional[str] = None


def _execute_sql_sync(
    catalog: Catalog, sql: str, read_only: bool = False, policy_resolver=None,
) -> dict:
    """Execute SQL query synchronously (runs in thread pool).

    Enforces max_result_rows limit before materializing data to prevent
    memory exhaustion from unbounded queries. ``read_only`` runs the query
    on a sandboxed DuckDB connection (core.sql_guard.lock_down).
    """
    logger.info(f"Executing SQL query: {sql[:100]}{'...' if len(sql) > 100 else ''}")
    start_time = time.perf_counter()

    try:
        result = query_sql(catalog, sql, read_only=read_only, policy_resolver=policy_resolver)
        execution_time_ms = (time.perf_counter() - start_time) * 1000

        # Enforce result size limit BEFORE materializing to dict (memory protection)
        max_rows = _get_max_result_rows()
        if max_rows > 0 and result.num_rows > max_rows:
            logger.warning(
                f"Query returned {result.num_rows} rows, exceeding limit of {max_rows}"
            )
            QUERY_EXECUTION_TOTAL.labels(status="error").inc()
            raise ValueError(
                f"Query returned {result.num_rows:,} rows, exceeding the maximum "
                f"of {max_rows:,}. Add a LIMIT clause or narrow your query."
            )

        schema = [{"name": f.name, "type": str(f.type)} for f in result.schema]
        data = sanitize_for_json(result.to_pydict())

        logger.info(f"Query completed: {result.num_rows} rows in {execution_time_ms:.1f}ms")
        QUERY_EXECUTION_TOTAL.labels(status="success").inc()
        return {
            "schema": schema,
            "data": data,
            "row_count": result.num_rows,
            "execution_time_ms": round(execution_time_ms, 2),
        }
    except Exception as e:
        execution_time_ms = (time.perf_counter() - start_time) * 1000
        logger.error(f"Query failed after {execution_time_ms:.1f}ms: {e}")
        QUERY_EXECUTION_TOTAL.labels(status="error").inc()
        raise


def _execute_table_query_sync(
    catalog: Catalog,
    table_identifier: str,
    columns: Optional[list[str]] = None,
    row_filter: Optional[str] = None,
    limit: Optional[int] = None,
) -> dict:
    """Execute table query synchronously (runs in thread pool)."""
    start_time = time.perf_counter()
    result = query_table(
        catalog,
        table_identifier,
        columns=columns,
        row_filter=row_filter,
        limit=limit,
    )
    execution_time_ms = (time.perf_counter() - start_time) * 1000

    schema = [{"name": f.name, "type": str(f.type)} for f in result.schema]
    data = sanitize_for_json(result.to_pydict())

    return {
        "schema": schema,
        "data": data,
        "row_count": result.num_rows,
        "execution_time_ms": round(execution_time_ms, 2),
    }


_auto_route_flag = None
_datafusion = None


def _auto_routing_enabled() -> bool:
    global _auto_route_flag
    if _auto_route_flag is None:
        from api.middleware.query_offload import _FlagCache, _default_flag_reader
        _auto_route_flag = _FlagCache(_default_flag_reader, key=AUTO_FLAG)
    return _auto_route_flag.enabled()


async def _route_query(body: "SQLQueryRequest") -> RouteDecision:
    """Pick the engine; catalog lookups run off the event loop."""
    if body.engine in ("duckdb", "datafusion"):
        return RouteDecision(body.engine, "explicit")
    auto = _auto_routing_enabled()
    if body.engine is None and not auto:
        return RouteDecision("duckdb", "default")
    catalog = get_catalog()
    loop = asyncio.get_event_loop()
    try:
        return await loop.run_in_executor(
            None,
            lambda: decide(body.engine, body.sql, auto, lambda t: table_size(catalog, t), Thresholds.from_env()),
        )
    except Exception as exc:  # noqa: BLE001 — routing must never fail a query
        logger.warning("Engine routing failed (%s); using DuckDB", exc)
        return RouteDecision("duckdb", "auto:error")


async def _execute_on_datafusion(body, request: Request, decision: RouteDecision):
    """Run on rust-flight. Returns None when an auto-routed query should fall back."""
    global _datafusion
    if _datafusion is None:
        _datafusion = DataFusionClient()
    _audit_query(request, "sql", body.sql, engine="datafusion", routed_reason=decision.reason)
    try:
        result = await _datafusion.query(body.sql, dict(request.headers), max_rows=_get_max_result_rows())
    except DataFusionError as e:
        if may_fall_back(decision, e.status, Thresholds.from_env()):
            logger.warning("DataFusion failed (%s) for an auto-routed query; falling back to DuckDB", e.status)
            record_route("datafusion", "error-fallback")
            return None
        _audit_query(request, "sql_error", body.sql, engine="datafusion", error=f"http_{e.status}")
        record_route("datafusion", "error")
        headers = {"Retry-After": e.retry_after} if e.retry_after else None
        raise HTTPException(status_code=e.status if e.status >= 400 else 502, detail=e.detail, headers=headers)
    _audit_query(request, "sql_complete", body.sql, row_count=result.get("row_count", 0), engine="datafusion")
    record_route("datafusion", decision.reason)
    return {**result, "engine": "datafusion", "routed_reason": decision.reason}


@router.post("/sql")
async def execute_sql_query(body: SQLQueryRequest, request: Request):
    """Execute a SQL query against the AI datalake tables.

    The query runs in a thread pool to avoid blocking other requests.
    Data policy checks are enforced when the data_policies feature flag is enabled.
    """
    # Per-user query rate limiting (stricter than global middleware)
    _check_query_rate_limit(request)

    sql = body.sql.strip()
    if not sql:
        raise HTTPException(status_code=400, detail="SQL query cannot be empty")

    if len(body.sql) > MAX_QUERY_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Query exceeds maximum length ({MAX_QUERY_LENGTH} bytes)"
        )

    _enforce_ddl_block(sql, request)
    if body.read_only:
        _require_read_only(body.sql)

    # CAT-261: cost-based engine routing. DataFusion applies Shield for the
    # caller itself (original SQL, caller's credential), so it returns here.
    decision = await _route_query(body)
    if decision.engine == "datafusion":
        routed = await _execute_on_datafusion(body, request, decision)
        if routed is not None:
            return routed
        decision = RouteDecision("duckdb", "auto:fallback", decision.est_bytes, decision.est_rows)

    # CAT-216: Shield row filters and column masks are applied by core.query
    # when it registers each table (policy resolver), never by rewriting SQL.
    _audit_query(request, "sql", body.sql)

    catalog = get_catalog()
    loop = asyncio.get_event_loop()

    try:
        result = await loop.run_in_executor(
            _get_executor(),
            _execute_sql_sync,
            catalog,
            body.sql,
            body.read_only,
            _policy_resolver(request),
        )
        _audit_query(request, "sql_complete", body.sql, row_count=result.get("row_count", 0), engine="duckdb")
        result["engine"] = "duckdb"
        result["routed_reason"] = decision.reason
        record_route("duckdb", decision.reason)

        # Publish query event
        try:
            from core.event_publishers import publish_query_event
            user = getattr(getattr(request, "state", None), "user", None)
            publish_query_event(
                event_types.QUERY_EXECUTED, body.sql,
                user_id=str(getattr(user, "id", "system")),
                user_email=getattr(user, "email", "system"),
                duration_ms=result.get("execution_time_ms"),
                row_count=result.get("row_count"),
            )
        except Exception as e:
            logger.warning("Failed to publish query event: %s", e)

        return result
    except PermissionError as e:
        _audit_query(request, "sql_error", body.sql, error="policy_denied")
        raise HTTPException(status_code=403, detail=str(e))
    except HTTPException:
        raise
    except ValueError as e:
        _audit_query(request, "sql_error", body.sql, error="result_too_large")
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        logger.error(f"Table loading error: {e}")
        _audit_query(request, "sql_error", body.sql, error="server_error")
        raise HTTPException(status_code=500, detail="Query execution failed due to a server error")
    except Exception as e:
        logger.error(f"Query error: {e}")
        _audit_query(request, "sql_error", body.sql, error="query_error")

        # Publish query failure event
        try:
            from core.event_publishers import publish_query_event
            user = getattr(getattr(request, "state", None), "user", None)
            publish_query_event(
                event_types.QUERY_FAILED, body.sql,
                user_id=str(getattr(user, "id", "system")),
                user_email=getattr(user, "email", "system"),
                error=str(e)[:500],
            )
        except Exception as exc:
            logger.warning("Failed to publish query failure event: %s", exc)

        raise HTTPException(status_code=400, detail="Query execution failed. Check SQL syntax and table references.")


def _execute_paginated_sql_sync(
    catalog: Catalog,
    sql: str,
    limit: int,
    offset: int,
    sort_column: Optional[str],
    sort_direction: str,
    policy_resolver=None,
) -> dict:
    """Execute paginated SQL query synchronously (runs in thread pool)."""
    logger.info(f"Executing paginated SQL: {sql[:100]}{'...' if len(sql) > 100 else ''}")
    start_time = time.perf_counter()

    try:
        result, total_count = query_sql_paginated(
            catalog, sql, limit, offset, sort_column, sort_direction,
            policy_resolver=policy_resolver,
        )
        execution_time_ms = (time.perf_counter() - start_time) * 1000

        schema = [{"name": f.name, "type": str(f.type)} for f in result.schema]
        data = sanitize_for_json(result.to_pydict())

        page = offset // limit if limit > 0 else 0

        logger.info(
            f"Paginated query completed: {result.num_rows} rows "
            f"(page {page}, total {total_count}) in {execution_time_ms:.1f}ms"
        )
        QUERY_EXECUTION_TOTAL.labels(status="success").inc()
        return {
            "schema": schema,
            "data": data,
            "row_count": result.num_rows,
            "total_count": total_count,
            "page": page,
            "page_size": limit,
            "execution_time_ms": round(execution_time_ms, 2),
        }
    except Exception as e:
        execution_time_ms = (time.perf_counter() - start_time) * 1000
        logger.error(f"Paginated query failed after {execution_time_ms:.1f}ms: {e}")
        QUERY_EXECUTION_TOTAL.labels(status="error").inc()
        raise


def _execute_column_stats_sync(
    catalog: Catalog, sql: str, column: str, policy_resolver=None,
) -> dict:
    """Execute column stats query synchronously (runs in thread pool)."""
    logger.info(f"Computing column stats for '{column}'")
    start_time = time.perf_counter()

    try:
        stats = query_column_stats(catalog, sql, column, policy_resolver=policy_resolver)
        execution_time_ms = (time.perf_counter() - start_time) * 1000
        logger.info(f"Column stats completed in {execution_time_ms:.1f}ms")
        return stats
    except Exception as e:
        execution_time_ms = (time.perf_counter() - start_time) * 1000
        logger.error(f"Column stats failed after {execution_time_ms:.1f}ms: {e}")
        raise


@router.post("/sql/paginated")
async def execute_paginated_sql_query(body: PaginatedSQLRequest, request: Request):
    """Execute a paginated SQL query with server-side sorting.

    Returns one page of results plus the total row count. Supports server-side
    sorting by specifying sort_column and sort_direction.

    The query runs in a thread pool to avoid blocking other requests.
    Data policy checks are enforced when the data_policies feature flag is enabled.
    """
    # Per-user query rate limiting (stricter than global middleware)
    _check_query_rate_limit(request)

    sql = body.sql.strip()
    if not sql:
        raise HTTPException(status_code=400, detail="SQL query cannot be empty")

    if len(body.sql) > MAX_QUERY_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Query exceeds maximum length ({MAX_QUERY_LENGTH} bytes)"
        )

    _enforce_ddl_block(sql, request)

    # CAT-216: row filters/masks are applied at table registration.
    _audit_query(request, "sql_paginated", body.sql, limit=body.limit, offset=body.offset)

    catalog = get_catalog()
    loop = asyncio.get_event_loop()

    try:
        result = await loop.run_in_executor(
            _get_executor(),
            functools.partial(
                _execute_paginated_sql_sync,
                catalog,
                body.sql,
                body.limit,
                body.offset,
                body.sort_column,
                body.sort_direction,
                _policy_resolver(request),
            ),
        )
        _audit_query(request, "sql_paginated_complete", body.sql, row_count=result.get("row_count", 0))
        return result
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except RuntimeError as e:
        logger.error(f"Paginated query failed (table loading): {e}")
        _audit_query(request, "sql_paginated_error", body.sql, error="server_error")
        raise HTTPException(status_code=500, detail="Query execution failed due to a server error")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Paginated query error: {e}")
        _audit_query(request, "sql_paginated_error", body.sql, error="query_error")
        raise HTTPException(status_code=400, detail="Query execution failed. Check SQL syntax and table references.")


@router.post("/sql/column-stats")
async def get_sql_column_stats(request: ColumnStatsRequest, http_request: Request):
    """Compute statistics for a single column from a SQL query result.

    Returns count, null count, distinct count, and type-dependent stats:
    - Numeric: min, max, mean, stddev, histogram (20 bins)
    - Categorical: top 10 values with counts

    The query runs in a thread pool to avoid blocking other requests.
    Data policy checks are enforced when the data_policies feature flag is enabled.
    """
    sql = request.sql.strip()
    if not sql:
        raise HTTPException(status_code=400, detail="SQL query cannot be empty")

    if len(request.sql) > MAX_QUERY_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Query exceeds maximum length ({MAX_QUERY_LENGTH} bytes)"
        )

    if not request.column.strip():
        raise HTTPException(status_code=400, detail="Column name cannot be empty")

    # CAT-84: the most expensive query endpoint (re-runs the base query per stat)
    # shares the per-user query rate limit with /query/sql.
    _check_query_rate_limit(http_request)

    _enforce_ddl_block(sql, http_request)

    # Check data policies (access check only — stats are scalar aggregates).
    try:
        masking_directives, _row_filters = _check_data_policies_with_masking(request.sql, http_request)
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))

    # If the requested column is masked, deny stats (they would leak data).
    if masking_directives:
        col_lower = request.column.strip().lower()
        for d in masking_directives:
            if d.column.lower() == col_lower:
                raise HTTPException(
                    status_code=403,
                    detail=f"Column '{request.column}' is masked by data policy. Statistics are not available for masked columns.",
                )

    catalog = get_catalog()
    loop = asyncio.get_event_loop()

    try:
        result = await loop.run_in_executor(
            _get_executor(),
            functools.partial(
                _execute_column_stats_sync,
                catalog,
                request.sql,
                request.column,
                _policy_resolver(http_request),
            ),
        )
        return result
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except HTTPException:
        raise
    except RuntimeError as e:
        logger.error(f"Column stats failed (table loading): {e}")
        raise HTTPException(status_code=500, detail="Column statistics computation failed due to a server error")
    except Exception as e:
        logger.error(f"Column stats error: {e}")
        raise HTTPException(status_code=400, detail="Column statistics computation failed. Check SQL syntax and column name.")


def _execute_explain_sync(
    catalog: Catalog, sql: str, analyze: bool, policy_resolver=None,
) -> dict:
    """Execute EXPLAIN query synchronously (runs in thread pool)."""
    from core.query import _setup_duckdb_with_tables

    start_time = time.perf_counter()
    con, expanded_sql = _setup_duckdb_with_tables(catalog, sql, policy_resolver=policy_resolver)

    try:
        # Execute EXPLAIN (or EXPLAIN ANALYZE)
        explain_prefix = "EXPLAIN ANALYZE" if analyze else "EXPLAIN"
        explain_sql = f"{explain_prefix} {expanded_sql}"
        result = con.execute(explain_sql).fetchall()

        execution_time_ms = (time.perf_counter() - start_time) * 1000

        # Combine all rows of the plan into a single string
        # DuckDB EXPLAIN returns (explain_key, explain_value) tuples
        # We want the explain_value (index 1) which contains the plan text
        plan_lines = [str(row[1]) if len(row) > 1 else str(row[0]) for row in result]
        plan = "\n".join(plan_lines)

        return {
            "plan": plan,
            "execution_time_ms": round(execution_time_ms, 2) if analyze else None,
            "analyze": analyze,
        }
    finally:
        con.close()


MAX_QUERY_LENGTH = 100_000  # 100KB limit

# SQL keywords that are blocked (DDL/DML). Only SELECT queries are allowed.
BLOCKED_SQL_KEYWORDS = {
    "DROP", "DELETE", "TRUNCATE", "ALTER", "CREATE", "INSERT", "UPDATE",
    "GRANT", "REVOKE", "VACUUM",
}


@router.post("/explain", response_model=ExplainResponse)
async def explain_sql_query(request: ExplainRequest, http_request: Request):
    """Get the execution plan for a SQL query.

    Returns the query plan from DuckDB. Use `analyze=true` to get actual
    execution metrics (EXPLAIN ANALYZE).

    The query runs in a thread pool to avoid blocking other requests.
    Data policy checks are enforced when the data_policies feature flag is enabled.
    """
    _check_query_rate_limit(http_request)

    sql = request.sql.strip()
    if not sql:
        raise HTTPException(status_code=400, detail="SQL query cannot be empty")

    if len(request.sql) > MAX_QUERY_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Query exceeds maximum length ({MAX_QUERY_LENGTH} bytes)"
        )

    _enforce_ddl_block(sql, http_request)

    # Data policies (access + row filters/masks) apply at table registration
    # — EXPLAIN ANALYZE executes the query (CAT-216).

    catalog = get_catalog()
    loop = asyncio.get_event_loop()

    try:
        result = await loop.run_in_executor(
            _get_executor(),
            functools.partial(
                _execute_explain_sync, catalog, request.sql, request.analyze,
                _policy_resolver(http_request),
            )
        )
        return result
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except HTTPException:
        raise
    except RuntimeError as e:
        logger.error(f"Explain failed (table loading): {e}")
        raise HTTPException(status_code=500, detail="Query plan generation failed due to a server error")
    except Exception as e:
        logger.error(f"Explain error: {e}")
        raise HTTPException(status_code=400, detail="Query plan generation failed. Check SQL syntax and table references.")


@router.post("")
async def execute_query(body: QueryRequest, request: Request):
    """Execute a query with optional filters.

    The query runs in a thread pool to avoid blocking other requests.
    """
    # Check data policies for the target table.
    masking_directives = []
    row_filter_directives = []
    try:
        masking_directives, row_filter_directives = _check_table_policies_with_masking(
            body.table_identifier, request
        )
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))

    # For table queries, row filters are applied as an additional row_filter condition.
    effective_row_filter = body.row_filter
    if row_filter_directives:
        filter_exprs = [d.expression for d in row_filter_directives if d.table == body.table_identifier]
        if filter_exprs:
            combined = " AND ".join(f"({e})" for e in filter_exprs)
            effective_row_filter = f"({combined}) AND ({body.row_filter})" if body.row_filter else combined

    catalog = get_catalog()
    loop = asyncio.get_event_loop()

    try:
        result = await loop.run_in_executor(
            _get_executor(),
            _execute_table_query_sync,
            catalog,
            body.table_identifier,
            body.columns,
            effective_row_filter,
            body.limit,
        )
        # Apply column masking to result data.
        if masking_directives and "data" in result:
            from core.data_policies.masking import apply_masking
            result_columns = [col["name"] for col in result.get("schema", [])]
            result["data"] = apply_masking(result["data"], masking_directives, result_columns)
        return result
    except Exception as e:
        logger.error(f"Table query failed for {body.table_identifier}: {e}")
        raise HTTPException(status_code=404, detail=f"Query failed for table: {body.table_identifier}")


@router.get("/{namespace:path}/{table_name}/count")
async def get_row_count(namespace: str, table_name: str):
    """Get row count for a table.

    Registered BEFORE the greedy ``/{namespace:path}/{table_name}`` route below:
    ``:path`` would otherwise swallow ``.../count`` (namespace="ns/table",
    table="count") and 404. The count runs in a thread pool to avoid blocking.
    """
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    loop = asyncio.get_event_loop()

    try:
        count = await loop.run_in_executor(
            _get_executor(),
            count_rows,
            catalog,
            table_identifier
        )
        return {"count": count, "table": table_identifier}
    except Exception as e:
        logger.error(f"Row count failed for {table_identifier}: {e}")
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")


@router.get("/{namespace:path}/{table_name}")
async def query_table_get(
    request: Request,
    namespace: str,
    table_name: str,
    columns: Optional[str] = Query(None, description="Comma-separated column names"),
    limit: int = Query(1000, ge=1, le=10000),
):
    """Query table data.

    The query runs in a thread pool to avoid blocking other requests.
    """
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    loop = asyncio.get_event_loop()

    # Check data policies for the target table.
    masking_directives = []
    row_filter_directives = []
    try:
        masking_directives, row_filter_directives = _check_table_policies_with_masking(
            table_identifier, request
        )
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))

    # Apply row filters as WHERE conditions.
    effective_row_filter = None
    if row_filter_directives:
        filter_exprs = [d.expression for d in row_filter_directives if d.table == table_identifier]
        if filter_exprs:
            effective_row_filter = " AND ".join(f"({e})" for e in filter_exprs)

    try:
        cols = columns.split(",") if columns else None
        result = await loop.run_in_executor(
            _get_executor(),
            _execute_table_query_sync,
            catalog,
            table_identifier,
            cols,
            effective_row_filter,
            limit,
        )
        # Apply column masking to result data.
        if masking_directives and "data" in result:
            from core.data_policies.masking import apply_masking
            result_columns = [col["name"] for col in result.get("schema", [])]
            result["data"] = apply_masking(result["data"], masking_directives, result_columns)
        return result
    except Exception as e:
        logger.error(f"Table query GET failed for {table_identifier}: {e}")
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")


def _execute_ctas_sync(
    catalog: Catalog,
    sql: str,
    target_table: str,
    mode: str,
    description: Optional[str],
    partition_by: Optional[list[PartitionFieldDefinition]] = None,
    policy_resolver=None,
) -> dict:
    """Execute CTAS operation synchronously (runs in thread pool)."""
    logger.info(f"CTAS: Executing SQL for target {target_table} with mode={mode}")
    start_time = time.perf_counter()

    # Parse target table identifier
    parts = target_table.split(".")
    if len(parts) != 3:
        raise ValueError(
            f"Invalid target table format: {target_table}. Expected 'catalog.namespace.table'"
        )
    catalog_name, namespace_name, table_name = parts

    # Convert partition_by definitions to PartitionField objects
    partition_fields: list[PartitionField] = []
    if partition_by:
        for pf_def in partition_by:
            try:
                transform = PartitionTransform(pf_def.transform)
            except ValueError:
                raise ValueError(f"Invalid partition transform: {pf_def.transform}")
            # Validate transform_arg for bucket/truncate transforms
            if transform in (PartitionTransform.BUCKET, PartitionTransform.TRUNCATE):
                if not pf_def.transform_arg or pf_def.transform_arg < 1:
                    raise ValueError(
                        f"Transform '{transform.value}' requires a positive transform_arg"
                    )
            partition_fields.append(
                PartitionField(
                    source_column=pf_def.source_column,
                    transform=transform,
                    transform_arg=pf_def.transform_arg,
                )
            )

    # Execute the SQL query to get result data
    try:
        result_table = query_sql(catalog, sql, policy_resolver=policy_resolver)
    except PermissionError:
        raise
    except Exception as e:
        logger.error(f"CTAS source query failed: {e}")
        raise ValueError("Source query execution failed. Check SQL syntax and table references.")

    if result_table.num_rows == 0:
        raise ValueError("Query returned no rows. Cannot create empty table.")

    namespace = f"{catalog_name}.{namespace_name}"

    # Use direct list_tables check to avoid caching issues with table_exists()
    try:
        existing_tables = catalog.list_tables(namespace)
    except Exception:
        existing_tables = []

    table_exists_in_namespace = table_name in existing_tables

    # Handle based on mode
    if mode == "create":
        if table_exists_in_namespace:
            raise ValueError(
                f"Table {target_table} already exists. Use 'replace' mode to overwrite "
                "or 'append' mode to add rows."
            )
        # Create new table from Arrow schema
        catalog.create_table_from_arrow(
            namespace=namespace,
            table_name=table_name,
            arrow_schema=result_table.schema,
            properties={
                "description": description or "",
                "domain": catalog_name,
                "database": namespace_name,
                "created_by": "ctas",
            },
            partition_by=partition_fields if partition_fields else None,
        )
        # Ingest the data
        rows = ingest_dataframe(catalog, target_table, result_table, "append")

    elif mode == "replace":
        # Always try to drop in replace mode (handles stale cache)
        try:
            catalog.drop_table(target_table)
            logger.info(f"CTAS: Dropped existing table {target_table}")
        except Exception as e:
            # Table might not exist, which is fine for replace mode
            logger.debug(f"CTAS: Table {target_table} not found for drop: {e}")

        # Create new table with force=True to skip stale cache check
        catalog.create_table_from_arrow(
            namespace=namespace,
            table_name=table_name,
            arrow_schema=result_table.schema,
            properties={
                "description": description or "",
                "domain": catalog_name,
                "database": namespace_name,
                "created_by": "ctas",
            },
            force=True,
            partition_by=partition_fields if partition_fields else None,
        )
        # Ingest the data
        rows = ingest_dataframe(catalog, target_table, result_table, "append")

    elif mode == "append":
        if not table_exists_in_namespace:
            raise ValueError(
                f"Table {target_table} not found. Use 'create' mode to create a new table."
            )
        # Append to existing table (partition_by is ignored for append mode)
        rows = ingest_dataframe(catalog, target_table, result_table, "append")

    else:
        raise ValueError(f"Invalid mode: {mode}. Must be 'create', 'replace', or 'append'.")

    execution_time_ms = (time.perf_counter() - start_time) * 1000
    logger.info(f"CTAS completed: {rows} rows written to {target_table} in {execution_time_ms:.1f}ms")

    # Build response
    schema = [{"name": f.name, "type": str(f.type)} for f in result_table.schema]

    return {
        "success": True,
        "table": target_table,
        "rows_written": rows,
        "schema": schema,
        "error": None,
    }


@router.post("/ctas", response_model=CTASResponse)
async def create_table_from_query(request: CTASRequest, http_request: Request):
    """Execute a SQL query and save results to a new or existing Iceberg table.

    This endpoint implements Create Table As Select (CTAS) functionality,
    allowing users to materialize query results into Iceberg tables.

    Rate limited to 20 queries/min per user.

    Data policy checks are enforced — masked columns will be materialized
    in their masked form to prevent policy bypass.

    **Modes:**
    - `create`: Creates a new table (fails if table exists)
    - `replace`: Drops existing table and creates new one with query results
    - `append`: Adds query results to an existing table (fails if table doesn't exist)

    **Target Table Format:**
    Must be a valid three-part identifier: `catalog.namespace.table`
    - All parts must be lowercase
    - Must start with a letter
    - Can only contain letters, numbers, and underscores

    **Example:**
    ```json
    {
        "sql": "SELECT player_id, year, SUM(runs) as total_runs FROM baseball.bronze.batting GROUP BY player_id, year",
        "target_table": "baseball.silver.player_yearly_runs",
        "mode": "create",
        "description": "Aggregated player runs by year"
    }
    ```
    """
    # Per-user query rate limiting (stricter than global middleware)
    _check_query_rate_limit(http_request)
    _enforce_ddl_block(request.sql.strip(), http_request)

    # Check data policies before executing source query.
    try:
        _masking, _row_filters = _check_data_policies_with_masking(request.sql, http_request)
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))

    _audit_query(
        http_request, "ctas", request.sql,
        target_table=request.target_table, mode=request.mode,
    )

    catalog = get_catalog()
    loop = asyncio.get_event_loop()

    try:
        # Use functools.partial to pass keyword argument partition_by
        ctas_func = functools.partial(
            _execute_ctas_sync,
            catalog,
            request.sql,
            request.target_table,
            request.mode,
            request.description,
            request.partition_by if request.partition_by else None,
            _policy_resolver(http_request),  # CAT-216: materialize filtered/masked rows only
        )
        result = await loop.run_in_executor(_get_executor(), ctas_func)
        _audit_query(
            http_request, "ctas_complete", request.sql,
            target_table=request.target_table, rows_written=result.get("rows_written", 0),
        )
        return result
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except ValueError as e:
        # Validation or business logic errors (safe to expose - these are user-facing messages)
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"CTAS failed for {request.target_table}: {e}")
        _audit_query(
            http_request, "ctas_error", request.sql,
            target_table=request.target_table, error="server_error",
        )
        raise HTTPException(status_code=500, detail="Failed to create table due to a server error")
