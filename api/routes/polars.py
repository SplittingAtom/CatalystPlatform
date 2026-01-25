"""Data wrangling API endpoints supporting Polars and Pandas engines."""

from typing import Any, Literal, Optional

import pandas as pd
import polars as pl
import pyarrow as pa
from fastapi import APIRouter, HTTPException, Query

from core.catalog import Catalog
from core.polars_wrangling.codegen import CodeGenerator as PolarsCodeGenerator
from core.polars_wrangling.executor import PolarsExecutor
from core.polars_wrangling.session import session_manager as polars_session_manager
from core.pandas_wrangling.codegen import PandasCodeGenerator
from core.pandas_wrangling.executor import PandasExecutor
from core.pandas_wrangling.session import pandas_session_manager
from core.query import sanitize_for_json
from models.wrangling import (
    CodeRequest,
    CodeResponse,
    ExecuteRequest,
    ExecuteResponse,
    PipelineRequest,
    PipelineResponse,
    SaveRequest,
    SaveResponse,
    SessionStartResponse,
    SessionState,
)

router = APIRouter(prefix="/polars", tags=["Data Wrangling"])

_catalog: Optional[Catalog] = None

# Track which engine each session uses
_session_engines: dict[str, Literal["polars", "pandas"]] = {}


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


def _load_table_as_pandas(table_identifier: str) -> pd.DataFrame:
    """Load an Iceberg table as a Pandas DataFrame."""
    catalog = get_catalog()
    table = catalog.get_table(table_identifier)
    arrow_table = table.scan().to_arrow()
    return arrow_table.to_pandas()


def _polars_df_to_response(df: pl.DataFrame, limit: int = 1000) -> dict[str, Any]:
    """Convert Polars DataFrame to response data."""
    schema = [
        {"name": name, "dtype": str(dtype), "nullable": True}
        for name, dtype in zip(df.columns, df.dtypes)
    ]

    preview = df.head(limit) if df.height > limit else df
    raw_data = preview.to_dict(as_series=False)
    data = sanitize_for_json(raw_data)

    return {
        "schema": schema,
        "row_count": df.height,
        "data": data,
    }


def _pandas_df_to_response(df: pd.DataFrame, limit: int = 1000) -> dict[str, Any]:
    """Convert Pandas DataFrame to response data."""
    schema = [
        {"name": name, "dtype": str(dtype), "nullable": True}
        for name, dtype in zip(df.columns, df.dtypes)
    ]

    preview = df.head(limit) if len(df) > limit else df
    raw_data = preview.to_dict(orient="list")
    data = sanitize_for_json(raw_data)

    return {
        "schema": schema,
        "row_count": len(df),
        "data": data,
    }


def _get_session_engine(session_id: str) -> Optional[Literal["polars", "pandas"]]:
    """Get the engine type for a session."""
    return _session_engines.get(session_id)


def _get_session_and_engine(session_id: str):
    """Get session and determine which engine it uses."""
    engine = _get_session_engine(session_id)

    if engine == "pandas":
        session = pandas_session_manager.get_session(session_id)
        return session, "pandas"
    elif engine == "polars":
        session = polars_session_manager.get_session(session_id)
        return session, "polars"
    else:
        # Try both managers (for backwards compatibility)
        session = polars_session_manager.get_session(session_id)
        if session:
            return session, "polars"
        session = pandas_session_manager.get_session(session_id)
        if session:
            return session, "pandas"
        return None, None


# ============================================================================
# Session Management
# ============================================================================


@router.post("/session/start", response_model=SessionStartResponse)
def start_session(
    source_table: str = Query(..., description="Source table identifier"),
    engine: Literal["polars", "pandas"] = Query("polars", description="Data processing engine"),
):
    """Start a new wrangling session with specified engine."""
    if engine == "pandas":
        try:
            df = _load_table_as_pandas(source_table)
        except Exception as e:
            raise HTTPException(status_code=404, detail=f"Table not found: {source_table}")

        session = pandas_session_manager.create_session(source_table, df)
        response_data = _pandas_df_to_response(df)
        _session_engines[session.session_id] = "pandas"
    else:
        try:
            df = _load_table_as_polars(source_table)
        except Exception as e:
            raise HTTPException(status_code=404, detail=f"Table not found: {source_table}")

        session = polars_session_manager.create_session(source_table, df)
        response_data = _polars_df_to_response(df)
        _session_engines[session.session_id] = "polars"

    return SessionStartResponse(
        session_id=session.session_id,
        schema_=response_data["schema"],
        row_count=response_data["row_count"],
        data=response_data["data"],
        engine=engine,
    )


@router.get("/session/{session_id}", response_model=SessionState)
def get_session_state(session_id: str, limit: int = Query(1000, ge=1, le=10000)):
    """Get current session state and preview."""
    session, engine = _get_session_and_engine(session_id)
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
        engine=engine,
    )


@router.delete("/session/{session_id}")
def delete_session(session_id: str):
    """Delete a wrangling session."""
    engine = _get_session_engine(session_id)

    deleted = False
    if engine == "pandas" or engine is None:
        deleted = pandas_session_manager.delete_session(session_id) or deleted
    if engine == "polars" or engine is None:
        deleted = polars_session_manager.delete_session(session_id) or deleted

    if session_id in _session_engines:
        del _session_engines[session_id]

    if deleted:
        return {"status": "deleted", "session_id": session_id}
    raise HTTPException(status_code=404, detail=f"Session not found: {session_id}")


@router.get("/sessions")
def list_sessions():
    """List all active wrangling sessions."""
    polars_sessions = polars_session_manager.list_sessions()
    pandas_sessions = pandas_session_manager.list_sessions()

    # Add engine info to polars sessions
    for s in polars_sessions:
        s["engine"] = "polars"

    return {"sessions": polars_sessions + pandas_sessions}


# ============================================================================
# Operations
# ============================================================================


@router.post("/session/{session_id}/execute", response_model=ExecuteResponse)
def execute_operations(session_id: str, request: ExecuteRequest):
    """Execute operations on a session (preview or apply)."""
    session, engine = _get_session_and_engine(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"Session not found: {session_id}")

    try:
        if engine == "pandas":
            executor = PandasExecutor(table_loader=_load_table_as_pandas)
            result_df = executor.execute_pipeline(session.current_df, request.operations)
            response_data = _pandas_df_to_response(result_df, request.limit)
        else:
            executor = PolarsExecutor(table_loader=_load_table_as_polars)
            result_df = executor.execute_pipeline(session.current_df, request.operations)
            response_data = _polars_df_to_response(result_df, request.limit)
    except Exception as e:
        return ExecuteResponse(
            schema_=[],
            row_count=0,
            data=None,
            applied=False,
            error=str(e),
        )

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
    session, engine = _get_session_and_engine(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"Session not found: {session_id}")

    if session.undo():
        if engine == "pandas":
            response_data = _pandas_df_to_response(session.current_df)
        else:
            response_data = _polars_df_to_response(session.current_df)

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
    session, engine = _get_session_and_engine(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"Session not found: {session_id}")

    session.reset()

    if engine == "pandas":
        response_data = _pandas_df_to_response(session.current_df)
    else:
        response_data = _polars_df_to_response(session.current_df)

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
    session, engine = _get_session_and_engine(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"Session not found: {session_id}")

    catalog = get_catalog()

    try:
        if engine == "pandas":
            arrow_table = pa.Table.from_pandas(session.current_df)
            row_count = len(session.current_df)
        else:
            arrow_table = session.current_df.to_arrow()
            row_count = session.current_df.height

        table = catalog.get_table(request.target_table)

        if request.mode == "overwrite":
            table.overwrite(arrow_table)
        else:
            table.append(arrow_table)

        return SaveResponse(
            success=True,
            rows_written=row_count,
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
    session, engine = _get_session_and_engine(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"Session not found: {session_id}")

    if engine == "pandas":
        generator = PandasCodeGenerator(session.source_table)
    else:
        generator = PolarsCodeGenerator(session.source_table)

    if request.format == "function":
        code = generator.generate_function(
            request.operations,
            function_name=request.function_name or "transform_data"
        )
    else:
        code = generator.generate(request.operations)

    return CodeResponse(code=code)


# ============================================================================
# Stateless Pipeline
# ============================================================================


@router.post("/pipeline", response_model=PipelineResponse)
def execute_pipeline(
    request: PipelineRequest,
    engine: Literal["polars", "pandas"] = Query("polars", description="Data processing engine"),
):
    """Execute a pipeline without a session (stateless)."""
    try:
        if engine == "pandas":
            df = _load_table_as_pandas(request.source_table)
            executor = PandasExecutor(table_loader=_load_table_as_pandas)
            result_df = executor.execute_pipeline(df, request.operations)
            response_data = _pandas_df_to_response(result_df, request.limit)
            generator = PandasCodeGenerator(request.source_table)
        else:
            df = _load_table_as_polars(request.source_table)
            executor = PolarsExecutor(table_loader=_load_table_as_polars)
            result_df = executor.execute_pipeline(df, request.operations)
            response_data = _polars_df_to_response(result_df, request.limit)
            generator = PolarsCodeGenerator(request.source_table)
    except Exception as e:
        if "not found" in str(e).lower() or "does not exist" in str(e).lower():
            raise HTTPException(status_code=404, detail=f"Table not found: {request.source_table}")
        return PipelineResponse(
            schema_=[],
            row_count=0,
            data={},
            code="",
            error=str(e),
        )

    code = generator.generate(request.operations)

    return PipelineResponse(
        schema_=response_data["schema"],
        row_count=response_data["row_count"],
        data=response_data["data"],
        code=code,
        error=None,
    )
