"""Polars wrangling API endpoints."""

import math
from typing import Any, Optional

import polars as pl
from fastapi import APIRouter, HTTPException, Query

from core.catalog import Catalog
from core.polars_wrangling.codegen import CodeGenerator
from core.polars_wrangling.executor import PolarsExecutor
from core.polars_wrangling.session import session_manager
from models.wrangling import (
    CodeRequest,
    CodeResponse,
    ExecuteRequest,
    ExecuteResponse,
    Operation,
    PipelineRequest,
    PipelineResponse,
    SaveRequest,
    SaveResponse,
    SessionStartResponse,
    SessionState,
)

router = APIRouter(prefix="/polars", tags=["Polars Wrangling"])

_catalog: Optional[Catalog] = None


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


def _load_table_as_polars(table_identifier: str) -> pl.DataFrame:
    """Load an Iceberg table as a Polars DataFrame."""
    catalog = get_catalog()
    table = catalog.get_table(table_identifier)
    arrow_table = table.scan().to_arrow()
    return pl.from_arrow(arrow_table)


def _sanitize_for_json(data: dict[str, Any]) -> dict[str, Any]:
    """Replace NaN and Inf values with None for JSON serialization."""

    def clean_value(v):
        if isinstance(v, float):
            if math.isnan(v) or math.isinf(v):
                return None
        return v

    return {
        key: [clean_value(v) for v in values] if isinstance(values, list) else values
        for key, values in data.items()
    }


def _df_to_response(df: pl.DataFrame, limit: int = 1000) -> dict[str, Any]:
    """Convert DataFrame to response data."""
    schema = [
        {"name": name, "dtype": str(dtype), "nullable": True}
        for name, dtype in zip(df.columns, df.dtypes)
    ]

    preview = df.head(limit) if df.height > limit else df
    # Convert to dict with as_series=False to get lists instead of Series
    raw_data = preview.to_dict(as_series=False)
    data = _sanitize_for_json(raw_data)

    return {
        "schema": schema,
        "row_count": df.height,
        "data": data,
    }


# ============================================================================
# Session Management
# ============================================================================


@router.post("/session/start", response_model=SessionStartResponse)
def start_session(source_table: str = Query(..., description="Source table identifier")):
    """Start a new wrangling session."""
    try:
        df = _load_table_as_polars(source_table)
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {source_table}")

    session = session_manager.create_session(source_table, df)
    response_data = _df_to_response(df)

    return SessionStartResponse(
        session_id=session.session_id,
        schema_=response_data["schema"],
        row_count=response_data["row_count"],
        data=response_data["data"],
    )


@router.get("/session/{session_id}", response_model=SessionState)
def get_session_state(session_id: str, limit: int = Query(1000, ge=1, le=10000)):
    """Get current session state and preview."""
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"Session not found: {session_id}")

    return SessionState(
        session_id=session.session_id,
        source_table=session.source_table,
        schema_=session.schema,
        row_count=session.row_count,
        history_length=len(session.history),
        can_undo=session.can_undo,
        applied_operations=session.applied_operations,
    )


@router.delete("/session/{session_id}")
def delete_session(session_id: str):
    """Delete a wrangling session."""
    if session_manager.delete_session(session_id):
        return {"status": "deleted", "session_id": session_id}
    raise HTTPException(status_code=404, detail=f"Session not found: {session_id}")


@router.get("/sessions")
def list_sessions():
    """List all active wrangling sessions."""
    return {"sessions": session_manager.list_sessions()}


# ============================================================================
# Operations
# ============================================================================


@router.post("/session/{session_id}/execute", response_model=ExecuteResponse)
def execute_operations(session_id: str, request: ExecuteRequest):
    """Execute operations on a session (preview or apply)."""
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"Session not found: {session_id}")

    executor = PolarsExecutor(table_loader=_load_table_as_polars)

    try:
        result_df = executor.execute_pipeline(session.current_df, request.operations)
    except Exception as e:
        return ExecuteResponse(
            schema_=[],
            row_count=0,
            data=None,
            applied=False,
            error=str(e),
        )

    response_data = _df_to_response(result_df, request.limit)

    if not request.preview:
        for op in request.operations:
            if op.enabled:
                session.apply_operation(result_df, op, f"{op.type.value}")

    return ExecuteResponse(
        schema_=response_data["schema"],
        row_count=response_data["row_count"],
        data=response_data["data"],
        applied=not request.preview,
        error=None,
    )


@router.post("/session/{session_id}/undo")
def undo_operation(session_id: str):
    """Undo the last applied operation."""
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"Session not found: {session_id}")

    if session.undo():
        response_data = _df_to_response(session.current_df)
        return {
            "success": True,
            "schema": response_data["schema"],
            "row_count": response_data["row_count"],
            "data": response_data["data"],
            "can_undo": session.can_undo,
        }
    else:
        return {"success": False, "message": "Nothing to undo"}


@router.post("/session/{session_id}/reset")
def reset_session(session_id: str):
    """Reset session to original data."""
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"Session not found: {session_id}")

    session.reset()
    response_data = _df_to_response(session.current_df)

    return {
        "success": True,
        "schema": response_data["schema"],
        "row_count": response_data["row_count"],
        "data": response_data["data"],
    }


# ============================================================================
# Save & Export
# ============================================================================


@router.post("/session/{session_id}/save", response_model=SaveResponse)
def save_to_table(session_id: str, request: SaveRequest):
    """Save current session data to an Iceberg table."""
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"Session not found: {session_id}")

    catalog = get_catalog()

    try:
        arrow_table = session.current_df.to_arrow()
        table = catalog.get_table(request.target_table)

        if request.mode == "overwrite":
            table.overwrite(arrow_table)
        else:
            table.append(arrow_table)

        return SaveResponse(
            success=True,
            rows_written=session.current_df.height,
            error=None,
        )
    except Exception as e:
        return SaveResponse(
            success=False,
            rows_written=0,
            error=str(e),
        )


@router.post("/session/{session_id}/code", response_model=CodeResponse)
def generate_code(session_id: str, request: CodeRequest):
    """Generate Python code for operations."""
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"Session not found: {session_id}")

    generator = CodeGenerator(session.source_table)
    code = generator.generate(request.operations)

    return CodeResponse(code=code)


# ============================================================================
# Stateless Pipeline
# ============================================================================


@router.post("/pipeline", response_model=PipelineResponse)
def execute_pipeline(request: PipelineRequest):
    """Execute a pipeline without a session (stateless)."""
    try:
        df = _load_table_as_polars(request.source_table)
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {request.source_table}")

    executor = PolarsExecutor(table_loader=_load_table_as_polars)

    try:
        result_df = executor.execute_pipeline(df, request.operations)
    except Exception as e:
        return PipelineResponse(
            schema_=[],
            row_count=0,
            data={},
            code="",
            error=str(e),
        )

    response_data = _df_to_response(result_df, request.limit)
    generator = CodeGenerator(request.source_table)
    code = generator.generate(request.operations)

    return PipelineResponse(
        schema_=response_data["schema"],
        row_count=response_data["row_count"],
        data=response_data["data"],
        code=code,
        error=None,
    )
