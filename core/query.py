"""Data query functions for reading from Iceberg tables."""

import math
import re
from typing import Any, Optional

import pyarrow as pa
import pyarrow.compute as pc

from core.catalog import Catalog


def sanitize_for_json(data: dict[str, Any]) -> dict[str, Any]:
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


def query_table(
    catalog: Catalog,
    table_identifier: str,
    columns: Optional[list[str]] = None,
    row_filter: Optional[str] = None,
    limit: Optional[int] = None,
) -> pa.Table:
    """
    Query an Iceberg table and return results as a PyArrow Table.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (domain.database.table)
        columns: Optional list of columns to select (all if None)
        row_filter: Optional filter expression string
        limit: Optional limit on number of rows returned

    Returns:
        PyArrow Table with query results
    """
    table = catalog.get_table(table_identifier)
    selected = tuple(columns) if columns else ("*",)
    scan_kwargs: dict[str, Any] = {"selected_fields": selected}
    if row_filter is not None:
        scan_kwargs["row_filter"] = row_filter
    if limit is not None:
        scan_kwargs["limit"] = limit
    scan = table.scan(**scan_kwargs)
    return scan.to_arrow()


def query_sql(
    catalog: Catalog,
    sql: str,
) -> pa.Table:
    """
    Execute a SQL query using DuckDB against the catalog.

    Args:
        catalog: The catalog instance
        sql: SQL query string

    Returns:
        PyArrow Table with query results

    Note:
        Tables are referenced as 'namespace.table_name' and will be
        converted to underscore format for DuckDB compatibility.
    """
    import duckdb

    con = duckdb.connect()
    table_mapping: dict[str, str] = {}

    # Register all tables from the catalog with DuckDB
    for namespace in catalog.list_namespaces():
        for table_name in catalog.list_tables(namespace):
            full_name = f"{namespace}.{table_name}"
            table = catalog.get_table(full_name)
            arrow_table = table.scan().to_arrow()
            # Register with underscore-separated name for SQL compatibility
            sql_name = full_name.replace(".", "_")
            table_mapping[full_name] = sql_name
            con.register(sql_name, arrow_table)

    # Preprocess SQL to replace dotted table names with underscore versions
    processed_sql = sql
    for dotted_name in sorted(table_mapping.keys(), key=len, reverse=True):
        safe_name = table_mapping[dotted_name]
        processed_sql = processed_sql.replace(f'"{dotted_name}"', safe_name)
        processed_sql = processed_sql.replace(f"'{dotted_name}'", safe_name)
        processed_sql = re.sub(
            rf"\b{re.escape(dotted_name)}\b", safe_name, processed_sql
        )

    result = con.execute(processed_sql).fetch_arrow_table()
    con.close()
    return result


def get_table_schema(
    catalog: Catalog,
    table_identifier: str,
) -> dict[str, Any]:
    """
    Get the schema of an Iceberg table.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (domain.database.table)

    Returns:
        Dictionary with schema information
    """
    table = catalog.get_table(table_identifier)
    schema = table.schema()

    fields = []
    for field in schema.fields:
        fields.append({
            "id": field.field_id,
            "name": field.name,
            "type": str(field.field_type),
            "required": field.required,
        })

    return {
        "table": table_identifier,
        "schema_id": schema.schema_id,
        "fields": fields,
    }


def list_snapshots(
    catalog: Catalog,
    table_identifier: str,
) -> list[dict[str, Any]]:
    """
    List all snapshots (versions) of an Iceberg table.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (domain.database.table)

    Returns:
        List of snapshot metadata dictionaries
    """
    table = catalog.get_table(table_identifier)
    snapshots = []

    for snapshot in table.snapshots():
        if snapshot.summary:
            operation = (
                str(snapshot.summary.operation.value)
                if hasattr(snapshot.summary.operation, "value")
                else str(snapshot.summary.operation)
            )
            summary = (
                dict(snapshot.summary.additional_properties)
                if hasattr(snapshot.summary, "additional_properties")
                else {}
            )
        else:
            operation = "unknown"
            summary = {}

        snapshots.append({
            "snapshot_id": snapshot.snapshot_id,
            "timestamp_ms": snapshot.timestamp_ms,
            "operation": operation,
            "summary": summary,
        })

    return snapshots


def get_table_metadata(
    catalog: Catalog,
    table_identifier: str,
) -> dict[str, Any]:
    """
    Get metadata about an Iceberg table.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (domain.database.table)

    Returns:
        Dictionary with table metadata
    """
    table = catalog.get_table(table_identifier)
    metadata = table.metadata

    return {
        "table": table_identifier,
        "format_version": metadata.format_version,
        "location": metadata.location,
        "properties": metadata.properties,
        "current_snapshot_id": metadata.current_snapshot_id,
        "last_updated_ms": metadata.last_updated_ms,
    }


def count_rows(
    catalog: Catalog,
    table_identifier: str,
    row_filter: Optional[str] = None,
) -> int:
    """
    Count rows in a table.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (domain.database.table)
        row_filter: Optional filter expression

    Returns:
        Number of rows
    """
    table = catalog.get_table(table_identifier)
    scan_kwargs: dict[str, Any] = {}
    if row_filter is not None:
        scan_kwargs["row_filter"] = row_filter
    scan = table.scan(**scan_kwargs)
    return scan.to_arrow().num_rows


def get_column_statistics(
    catalog: Catalog,
    table_identifier: str,
    columns: Optional[list[str]] = None,
) -> dict[str, Any]:
    """
    Get basic statistics for table columns.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (domain.database.table)
        columns: Optional list of columns (all if None)

    Returns:
        Dictionary with column statistics
    """
    table = catalog.get_table(table_identifier)
    arrow_table = table.scan().to_arrow()

    if columns:
        col_list = columns
    else:
        col_list = arrow_table.column_names

    stats: dict[str, Any] = {}
    for col_name in col_list:
        if col_name not in arrow_table.column_names:
            continue

        col = arrow_table.column(col_name)
        col_type = str(col.type)

        col_stats: dict[str, Any] = {
            "type": col_type,
            "count": arrow_table.num_rows,
            "null_count": col.null_count,
        }

        # Numeric stats
        if any(t in col_type.lower() for t in ["int", "float", "double"]):
            try:
                col_stats["min"] = pc.min(col).as_py()
                col_stats["max"] = pc.max(col).as_py()
                col_stats["mean"] = pc.mean(col).as_py()
                col_stats["sum"] = pc.sum(col).as_py()
            except Exception:
                pass

        # String stats
        elif any(t in col_type.lower() for t in ["string", "utf8"]):
            try:
                unique_count = pc.count_distinct(col).as_py()
                col_stats["unique_count"] = unique_count

                if unique_count <= 100:
                    unique_vals = pc.unique(col).to_pylist()[:10]
                    col_stats["sample_values"] = unique_vals
            except Exception:
                pass

        stats[col_name] = col_stats

    return {
        "table": table_identifier,
        "row_count": arrow_table.num_rows,
        "column_stats": stats,
    }
