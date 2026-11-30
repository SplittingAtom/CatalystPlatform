"""Arrow IPC export endpoint for tables and views.

Allows downloading dataset contents as Apache Arrow IPC files,
preserving column types for consumption by Pandas, Polars, DuckDB, R Arrow, etc.
"""

import asyncio
import functools
import io
import logging
import re
import time

import pyarrow as pa
import pyarrow.ipc as ipc
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from config.settings import is_feature_enabled
from core.catalog import Catalog
from core.query import query_sql

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/export", tags=["Export"])

_catalog = None

DEFAULT_LIMIT = 100_000
MAX_LIMIT = 1_000_000

_IDENTIFIER_RE = re.compile(
    r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$"
)


def set_catalog(catalog: Catalog) -> None:
    """Set the catalog instance (called from main.py startup)."""
    global _catalog
    _catalog = catalog


def get_catalog() -> Catalog:
    """Get or create the catalog instance."""
    global _catalog
    if _catalog is None:
        _catalog = Catalog()
    return _catalog


@router.get("/arrow")
async def export_arrow(
    request: Request,
    type: str = Query(..., description="Entity type: table or view"),
    identifier: str = Query(..., description="Three-part identifier: catalog.namespace.name"),
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description="Maximum rows to export"),
):
    """Export a table or view as an Arrow IPC file.

    Requires the arrow_export_enabled feature flag.
    Enforces data policies (row filters and column masking).
    """
    if not is_feature_enabled("arrow_export_enabled"):
        raise HTTPException(status_code=404, detail="Arrow export is not enabled")

    from api.lake_read_gate import require_lake_read

    require_lake_read(request)

    if type not in ("table", "view"):
        raise HTTPException(status_code=400, detail="type must be 'table' or 'view'")

    if not _IDENTIFIER_RE.match(identifier):
        raise HTTPException(
            status_code=400,
            detail="identifier must be a three-part dotted name (catalog.namespace.name) using lowercase letters, numbers, and underscores",
        )

    # Rate limiting
    from api.routes.query import _check_query_rate_limit
    _check_query_rate_limit(request)

    # Build SQL - identifier is safe (validated by _IDENTIFIER_RE above to
    # contain only lowercase letters, digits, underscores, and dots)
    sql = f"SELECT * FROM {identifier} LIMIT {limit}"

    # CAT-216: Shield access, row filters and masks are enforced by core.query
    # at table registration (policy resolver) — never by rewriting the SQL.
    from api.routes.query import _policy_resolver

    # Audit log
    from api.routes.query import _audit_query
    _audit_query(request, "arrow_export", sql, identifier=identifier, limit=limit)

    catalog = get_catalog()
    loop = asyncio.get_event_loop()

    try:
        from api.routes.query import _get_executor

        start_time = time.perf_counter()
        result_table: pa.Table = await loop.run_in_executor(
            _get_executor(),
            functools.partial(query_sql, catalog, sql, policy_resolver=_policy_resolver(request)),
        )
        execution_time_ms = (time.perf_counter() - start_time) * 1000
        logger.info(
            f"Arrow export query completed: {result_table.num_rows} rows "
            f"in {execution_time_ms:.1f}ms for {identifier}"
        )

        # Serialize to Arrow IPC
        buf = io.BytesIO()
        writer = ipc.RecordBatchFileWriter(buf, result_table.schema)
        writer.write_table(result_table)
        writer.close()
        arrow_bytes = buf.getvalue()

        _audit_query(
            request, "arrow_export_complete", sql,
            identifier=identifier,
            row_count=result_table.num_rows,
            bytes=len(arrow_bytes),
            execution_time_ms=round(execution_time_ms, 2),
        )

        filename = f"{identifier}.arrow"

        return Response(
            content=arrow_bytes,
            media_type="application/vnd.apache.arrow.file",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Content-Length": str(len(arrow_bytes)),
            },
        )

    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except HTTPException:
        raise
    except ValueError as e:
        _audit_query(request, "arrow_export_error", sql, identifier=identifier, error="bad_query")
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        logger.error(f"Arrow export table loading error for {identifier}: {e}")
        _audit_query(request, "arrow_export_error", sql, identifier=identifier, error="server_error")
        raise HTTPException(status_code=500, detail="Arrow export failed due to a server error")
    except Exception as e:
        logger.error(f"Arrow export failed for {identifier}: {e}")
        _audit_query(request, "arrow_export_error", sql, identifier=identifier, error=str(e)[:500])
        raise HTTPException(status_code=500, detail="Arrow export failed due to a server error")
