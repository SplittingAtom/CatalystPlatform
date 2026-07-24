"""Data ingestion functions for loading data into Iceberg tables."""

import re
from pathlib import Path
from typing import Literal, Optional

import pyarrow as pa
import pyarrow.csv as pcsv
import pyarrow.json as pjson
import pyarrow.parquet as pq

from core.catalog import Catalog

OverwriteMode = Literal["append", "overwrite"]


def normalize_column_name(name: str) -> str:
    """Normalize column name to lowercase snake_case."""
    # Insert underscore before uppercase letters (camelCase -> camel_case)
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    # Replace non-alphanumeric with underscore
    s = re.sub(r"[^a-zA-Z0-9]", "_", s)
    # Lowercase
    s = s.lower()
    # Remove consecutive underscores
    s = re.sub(r"_+", "_", s)
    # Remove leading/trailing underscores
    s = s.strip("_")
    # Ensure starts with letter
    if s and s[0].isdigit():
        s = "c_" + s
    return s or "column"


def arrow_to_iceberg_type(arrow_type_str: str) -> str:
    """Map Arrow type string to Iceberg type."""
    t = arrow_type_str.lower()
    # Check string types first (including large_string, utf8, etc.)
    if "string" in t or "utf8" in t:
        return "string"
    # Preserve decimal precision/scale — e.g. "decimal128(15, 2)" ->
    # "decimal(15, 2)". Iceberg models decimals natively and both engines read
    # them back as Decimal128, so predicate comparisons stay exact. Without this
    # branch decimals fell through to "string", silently corrupting the data
    # (CAT-115 root cause; mirrors core/catalog.py arrow_type_to_iceberg).
    if t.startswith("decimal"):
        m = re.search(r"\((\d+)\s*,\s*(\d+)\)", t)
        if m:
            return f"decimal({m.group(1)}, {m.group(2)})"
    if "int64" in t:
        return "long"
    if "int32" in t or "int16" in t or "int8" in t:
        return "int"
    if "float64" in t or "double" in t:
        return "double"
    if "float32" in t or "float" in t:
        return "float"
    if "bool" in t:
        return "boolean"
    if "timestamp" in t:
        return "timestamp"
    if "date" in t:
        return "date"
    if "binary" in t:
        return "binary"
    return "string"


def ingest_dataframe(
    catalog: Catalog,
    table_identifier: str,
    df: pa.Table,
    mode: OverwriteMode = "append",
) -> int:
    """
    Ingest a PyArrow Table into an Iceberg table.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (catalog.namespace.table)
        df: PyArrow Table to ingest
        mode: 'append' to add rows, 'overwrite' to replace all data

    Returns:
        Number of rows ingested
    """
    # Writer: load UNCACHED (never commit against a cached/stale snapshot).
    table = catalog.get_table(table_identifier)

    if mode == "overwrite":
        table.overwrite(df)
    else:
        table.append(df)

    # New snapshot committed -> drop any cached read copy so readers see it.
    catalog.invalidate_table_cache(table_identifier)

    return df.num_rows


def ingest_csv(
    catalog: Catalog,
    table_identifier: str,
    file_path: str | Path,
    mode: OverwriteMode = "append",
    delimiter: str = ",",
    has_header: bool = True,
    column_names: Optional[list[str]] = None,
) -> int:
    """
    Ingest a CSV file into an Iceberg table.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (catalog.namespace.table)
        file_path: Path to the CSV file
        mode: 'append' to add rows, 'overwrite' to replace all data
        delimiter: CSV delimiter character
        has_header: Whether the CSV has a header row
        column_names: Optional list of column names (if no header)

    Returns:
        Number of rows ingested
    """
    read_options = pcsv.ReadOptions(
        column_names=column_names if not has_header else None,
    )
    parse_options = pcsv.ParseOptions(delimiter=delimiter)

    df = pcsv.read_csv(
        file_path,
        read_options=read_options,
        parse_options=parse_options,
    )

    return ingest_dataframe(catalog, table_identifier, df, mode)


def ingest_json(
    catalog: Catalog,
    table_identifier: str,
    file_path: str | Path,
    mode: OverwriteMode = "append",
) -> int:
    """
    Ingest a JSON lines file into an Iceberg table.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (catalog.namespace.table)
        file_path: Path to the JSON file (newline-delimited JSON)
        mode: 'append' to add rows, 'overwrite' to replace all data

    Returns:
        Number of rows ingested
    """
    df = pjson.read_json(file_path)
    return ingest_dataframe(catalog, table_identifier, df, mode)


def ingest_parquet(
    catalog: Catalog,
    table_identifier: str,
    file_path: str | Path,
    mode: OverwriteMode = "append",
) -> int:
    """
    Ingest a Parquet file into an Iceberg table.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (catalog.namespace.table)
        file_path: Path to the Parquet file
        mode: 'append' to add rows, 'overwrite' to replace all data

    Returns:
        Number of rows ingested
    """
    df = pq.read_table(file_path)
    return ingest_dataframe(catalog, table_identifier, df, mode)
