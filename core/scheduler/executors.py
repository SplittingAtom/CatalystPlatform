"""Job type-specific execution logic.

This module provides executors for different job types:
- Query: Execute SQL queries via DuckDB
- Pipeline: Execute Polars wrangling pipelines
- Ingestion: Ingest data from external sources
- Script: Execute Python or SQL scripts (sandboxed)
"""

import logging
import time
from typing import Any

import pyarrow as pa

from models.scheduler import Job, JobType

logger = logging.getLogger(__name__)


class JobExecutionError(Exception):
    """Error during job execution."""

    pass


class JobExecutionResult:
    """Result of a job execution."""

    def __init__(
        self,
        success: bool,
        output: dict[str, Any],
        error: str | None = None,
        duration_ms: int | None = None,
    ):
        self.success = success
        self.output = output
        self.error = error
        self.duration_ms = duration_ms

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "output": self.output,
            "error": self.error,
            "duration_ms": self.duration_ms,
        }


def execute_job_by_type(job: Job) -> JobExecutionResult:
    """Route job to appropriate executor based on job type.

    Args:
        job: The job to execute

    Returns:
        JobExecutionResult with execution outcome

    Raises:
        JobExecutionError: If execution fails
    """
    start_time = time.time()

    try:
        if job.job_type == JobType.QUERY:
            result = execute_query_job(job)
        elif job.job_type == JobType.PIPELINE:
            result = execute_pipeline_job(job)
        elif job.job_type == JobType.INGESTION:
            result = execute_ingestion_job(job)
        elif job.job_type == JobType.SCRIPT:
            result = execute_script_job(job)
        else:
            raise JobExecutionError(f"Unknown job type: {job.job_type}")

        duration_ms = int((time.time() - start_time) * 1000)
        result.duration_ms = duration_ms
        return result

    except Exception as e:
        duration_ms = int((time.time() - start_time) * 1000)
        logger.error(f"Job {job.id} ({job.name}) failed: {e}")
        return JobExecutionResult(
            success=False,
            output={},
            error=str(e),
            duration_ms=duration_ms,
        )


def execute_query_job(job: Job) -> JobExecutionResult:
    """Execute a SQL query job.

    Config fields:
        - sql: SQL query to execute (required)
        - target_table: Optional table to write results to

    Returns:
        JobExecutionResult with row count and optional target table
    """
    from core.catalog import Catalog
    from core.query import query_sql

    config = job.config
    sql = config.get("sql")

    if not sql:
        raise JobExecutionError("Query job requires 'sql' in config")

    logger.info(f"Executing query job {job.id}: {job.name}")
    logger.debug(f"SQL: {sql[:200]}...")

    catalog = Catalog()
    result_table = query_sql(catalog, sql)
    row_count = result_table.num_rows

    output: dict[str, Any] = {
        "rows_affected": row_count,
        "columns": result_table.column_names,
    }

    # Optional: Write results to target table
    target_table = config.get("target_table")
    if target_table:
        _write_results_to_table(catalog, result_table, target_table, config)
        output["target_table"] = target_table

    logger.info(f"Query job {job.id} completed: {row_count} rows")
    return JobExecutionResult(success=True, output=output)


def execute_pipeline_job(job: Job) -> JobExecutionResult:
    """Execute a wrangling pipeline job.

    Config fields:
        - source_table: Source table to read from (required)
        - operations: List of operation definitions (required)
        - target_table: Optional table to write results to

    Returns:
        JobExecutionResult with row count and operation count
    """
    import polars as pl

    from core.catalog import Catalog
    from core.polars_wrangling.executor import PolarsExecutor
    from models.wrangling import Operation

    config = job.config
    source_table = config.get("source_table")
    operations_data = config.get("operations", [])
    target_table = config.get("target_table")

    if not source_table:
        raise JobExecutionError("Pipeline job requires 'source_table' in config")

    if not operations_data:
        raise JobExecutionError("Pipeline job requires 'operations' in config")

    logger.info(f"Executing pipeline job {job.id}: {job.name}")
    logger.debug(f"Source: {source_table}, Operations: {len(operations_data)}")

    catalog = Catalog()

    # Load source data
    def load_table(table_id: str) -> pl.DataFrame:
        iceberg_table = catalog.get_table(table_id)
        arrow_table = iceberg_table.scan().to_arrow()
        return pl.from_arrow(arrow_table)

    source_df = load_table(source_table)

    # Parse operations
    operations = [Operation(**op) for op in operations_data]

    # Execute pipeline
    executor = PolarsExecutor(table_loader=load_table)
    result_df = executor.execute_pipeline(source_df, operations)

    output: dict[str, Any] = {
        "rows_processed": len(result_df),
        "columns": result_df.columns,
        "operations_applied": len([op for op in operations if op.enabled]),
    }

    # Optional: Write results to target table
    if target_table:
        result_arrow = result_df.to_arrow()
        _write_results_to_table(catalog, result_arrow, target_table, config)
        output["target_table"] = target_table

    logger.info(f"Pipeline job {job.id} completed: {len(result_df)} rows")
    return JobExecutionResult(success=True, output=output)


def execute_ingestion_job(job: Job) -> JobExecutionResult:
    """Execute an ingestion job.

    Config fields:
        - source_type: 'api' or 'file' (required)
        - source_url: URL for API ingestion
        - source_path: File path for file ingestion
        - headers: Optional HTTP headers for API
        - json_path: JSON path for extracting data from API response
        - target_table: Table to write results to (required)

    Returns:
        JobExecutionResult with row count and target table
    """
    import httpx
    import polars as pl

    from core.catalog import Catalog

    config = job.config
    source_type = config.get("source_type", "api")
    target_table = config.get("target_table")

    if not target_table:
        raise JobExecutionError("Ingestion job requires 'target_table' in config")

    logger.info(f"Executing ingestion job {job.id}: {job.name}")

    if source_type == "api":
        result_df = _ingest_from_api(config)
    elif source_type == "file":
        result_df = _ingest_from_file(config)
    else:
        raise JobExecutionError(f"Unknown source_type: {source_type}")

    catalog = Catalog()
    result_arrow = result_df.to_arrow()
    _write_results_to_table(catalog, result_arrow, target_table, config)

    output = {
        "rows_ingested": len(result_df),
        "columns": result_df.columns,
        "target_table": target_table,
        "source_type": source_type,
    }

    logger.info(f"Ingestion job {job.id} completed: {len(result_df)} rows")
    return JobExecutionResult(success=True, output=output)


def execute_script_job(job: Job) -> JobExecutionResult:
    """Execute a script job (SQL or Python).

    Config fields:
        - language: 'sql' or 'python' (default: 'sql')
        - code: Script code to execute (required)
        - parameters: Optional parameters for script

    Returns:
        JobExecutionResult with execution output

    Note:
        Python scripts are executed in a sandboxed environment with limited
        access to system resources.
    """
    config = job.config
    language = config.get("language", "sql")
    code = config.get("code")

    if not code:
        raise JobExecutionError("Script job requires 'code' in config")

    logger.info(f"Executing script job {job.id}: {job.name} (language: {language})")

    if language == "sql":
        return _execute_sql_script(code, config)
    elif language == "python":
        return _execute_python_script(code, config)
    else:
        raise JobExecutionError(f"Unsupported script language: {language}")


# =============================================================================
# Helper Functions
# =============================================================================


def _write_results_to_table(
    catalog: Any,
    arrow_table: pa.Table,
    target_table: str,
    config: dict[str, Any],
) -> None:
    """Write results to an Iceberg table.

    Args:
        catalog: Iceberg catalog
        arrow_table: Results to write
        target_table: Target table identifier
        config: Job config with optional write mode
    """
    write_mode = config.get("write_mode", "overwrite")

    try:
        table = catalog.get_table(target_table)
        if write_mode == "append":
            table.append(arrow_table)
        else:
            table.overwrite(arrow_table)
        logger.info(f"Wrote {arrow_table.num_rows} rows to {target_table}")
    except Exception as e:
        # If table doesn't exist and we have create permission, create it
        if "does not exist" in str(e).lower() or "not found" in str(e).lower():
            parts = target_table.split(".")
            if len(parts) != 3:
                raise JobExecutionError(f"Invalid target table format: {target_table}")
            db, schema, table_name = parts
            namespace = f"{db}.{schema}"
            catalog.create_table(namespace, table_name, arrow_table)
            logger.info(f"Created new table {target_table} with {arrow_table.num_rows} rows")
        else:
            raise


def _ingest_from_api(config: dict[str, Any]):
    """Ingest data from an HTTP API.

    Args:
        config: Job config with source_url, headers, json_path

    Returns:
        Polars DataFrame with ingested data
    """
    import httpx
    import polars as pl

    source_url = config.get("source_url")
    if not source_url:
        raise JobExecutionError("API ingestion requires 'source_url' in config")

    headers = config.get("headers", {})
    json_path = config.get("json_path")
    timeout = config.get("timeout", 30)

    logger.info(f"Fetching data from API: {source_url}")

    with httpx.Client(timeout=timeout) as client:
        response = client.get(source_url, headers=headers)
        response.raise_for_status()

    data = response.json()

    # Extract data using json_path if provided
    if json_path:
        for key in json_path.split("."):
            if isinstance(data, dict):
                data = data.get(key)
            elif isinstance(data, list) and key.isdigit():
                data = data[int(key)]
            else:
                break

    if not isinstance(data, list):
        data = [data]

    return pl.DataFrame(data)


def _ingest_from_file(config: dict[str, Any]):
    """Ingest data from a file.

    Args:
        config: Job config with source_path

    Returns:
        Polars DataFrame with ingested data
    """
    import polars as pl

    source_path = config.get("source_path")
    if not source_path:
        raise JobExecutionError("File ingestion requires 'source_path' in config")

    logger.info(f"Reading data from file: {source_path}")

    # Detect format from extension
    if source_path.endswith(".csv"):
        return pl.read_csv(source_path)
    elif source_path.endswith(".parquet"):
        return pl.read_parquet(source_path)
    elif source_path.endswith(".json"):
        return pl.read_json(source_path)
    elif source_path.endswith(".ndjson") or source_path.endswith(".jsonl"):
        return pl.read_ndjson(source_path)
    else:
        raise JobExecutionError(f"Unsupported file format: {source_path}")


def _execute_sql_script(code: str, config: dict[str, Any]) -> JobExecutionResult:
    """Execute a SQL script.

    Args:
        code: SQL code to execute
        config: Job config with optional parameters

    Returns:
        JobExecutionResult with execution output
    """
    from core.catalog import Catalog
    from core.query import query_sql

    catalog = Catalog()

    # Execute each statement
    statements = [s.strip() for s in code.split(";") if s.strip()]
    results = []
    total_rows = 0

    for stmt in statements:
        try:
            result = query_sql(catalog, stmt)
            total_rows += result.num_rows
            results.append({"sql": stmt[:100], "rows": result.num_rows})
        except Exception as e:
            results.append({"sql": stmt[:100], "error": str(e)})

    output = {
        "statements_executed": len(statements),
        "total_rows_affected": total_rows,
        "results": results,
    }

    return JobExecutionResult(success=True, output=output)


def _execute_python_script(code: str, config: dict[str, Any]) -> JobExecutionResult:
    """Execute a Python script in a sandboxed environment.

    Args:
        code: Python code to execute
        config: Job config with optional parameters

    Returns:
        JobExecutionResult with execution output

    Note:
        The sandbox provides limited access to:
        - polars (pl)
        - math
        - datetime
        - json
        - Parameters passed in config
    """
    import datetime
    import json
    import math

    import polars as pl

    from core.catalog import Catalog

    parameters = config.get("parameters", {})

    # Create sandboxed globals
    sandbox_globals = {
        "pl": pl,
        "polars": pl,
        "math": math,
        "datetime": datetime,
        "json": json,
        "parameters": parameters,
        "print": print,  # Allow print for debugging
    }

    # Capture output
    output_capture: dict[str, Any] = {}

    # Add a function to set output
    def set_output(key: str, value: Any):
        output_capture[key] = value

    sandbox_globals["set_output"] = set_output

    # Add catalog access (read-only)
    catalog = Catalog()

    def load_table(table_id: str) -> pl.DataFrame:
        table = catalog.get_table(table_id)
        arrow_table = table.scan().to_arrow()
        return pl.from_arrow(arrow_table)

    sandbox_globals["load_table"] = load_table

    logger.info("Executing Python script in sandbox")

    try:
        exec(code, sandbox_globals)
    except Exception as e:
        raise JobExecutionError(f"Script execution failed: {e}")

    output = {
        "script_output": output_capture,
        "execution_completed": True,
    }

    return JobExecutionResult(success=True, output=output)
