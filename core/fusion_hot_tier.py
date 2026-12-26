"""DuckDB hot tier manager for Fusion Tables.

Each Fusion Table has its own DuckDB file that buffers recent writes.
Connections are opened and closed per operation (not held long-term).
"""

import logging
import os
import re
from pathlib import Path

import duckdb
import pyarrow as pa

from core.duckdb_sandbox import fetch_arrow_table

logger = logging.getLogger(__name__)

# Iceberg type → DuckDB type mapping
_TYPE_MAP = {
    "string": "VARCHAR",
    "long": "BIGINT",
    "int": "INTEGER",
    "integer": "INTEGER",
    "float": "FLOAT",
    "double": "DOUBLE",
    "boolean": "BOOLEAN",
    "timestamp": "TIMESTAMP",
    "timestamptz": "TIMESTAMP",
    "date": "DATE",
    "binary": "BLOB",
    "uuid": "VARCHAR",
    "time": "VARCHAR",
}

# Regex for decimal(p,s)
_DECIMAL_RE = re.compile(r"^decimal\((\d+),\s*(\d+)\)$", re.IGNORECASE)


def _iceberg_type_to_duckdb(iceberg_type: str) -> str:
    """Convert an Iceberg type string to a DuckDB type."""
    lower = iceberg_type.lower().strip()
    if lower in _TYPE_MAP:
        return _TYPE_MAP[lower]

    match = _DECIMAL_RE.match(lower)
    if match:
        return f"DECIMAL({match.group(1)},{match.group(2)})"

    # Fallback
    return "VARCHAR"


class FusionHotTier:
    """Manages a DuckDB hot tier file for a single Fusion Table."""

    def __init__(self, hot_tier_path: str):
        self._path = hot_tier_path
        self._db_file = os.path.join(hot_tier_path, "hot.duckdb")

    @property
    def db_file(self) -> str:
        return self._db_file

    def create_table(self, schema_fields: list[dict]) -> None:
        """Create the DuckDB hot tier file and table.

        Args:
            schema_fields: List of dicts with 'name' and 'type' keys
                          (Iceberg type strings).
        """
        Path(self._path).mkdir(parents=True, exist_ok=True)

        columns = []
        for field in schema_fields:
            col_name = field["name"]
            duckdb_type = _iceberg_type_to_duckdb(field["type"])
            columns.append(f'"{col_name}" {duckdb_type}')

        if not columns:
            raise ValueError("Cannot create hot tier table with no columns")

        ddl = f"CREATE TABLE IF NOT EXISTS hot_data ({', '.join(columns)})"

        con = duckdb.connect(self._db_file)
        try:
            con.execute("PRAGMA enable_checkpoint_on_shutdown")
            con.execute(ddl)
        finally:
            con.close()

    def insert_rows(self, arrow_table: pa.Table) -> int:
        """Insert rows from an Arrow table into the hot tier.

        Columns in the incoming data are matched by name to the hot tier
        schema. Missing columns are filled with NULL.

        Returns:
            Number of rows inserted.
        """
        if arrow_table.num_rows == 0:
            return 0

        con = duckdb.connect(self._db_file)
        try:
            # Get hot tier column names
            result = con.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'hot_data' ORDER BY ordinal_position")
            hot_columns = [row[0] for row in result.fetchall()]

            incoming_columns = set(arrow_table.column_names)

            # Build SELECT with NULLs for missing columns
            select_parts = []
            for col in hot_columns:
                if col in incoming_columns:
                    select_parts.append(f'"{col}"')
                else:
                    select_parts.append(f'NULL AS "{col}"')

            con.register("_incoming", arrow_table)
            select_sql = ", ".join(select_parts)
            con.execute(f"INSERT INTO hot_data SELECT {select_sql} FROM _incoming")
            return arrow_table.num_rows
        finally:
            con.close()

    def read_all_as_arrow(self) -> pa.Table:
        """Read all hot tier data as an Arrow table."""
        con = duckdb.connect(self._db_file, read_only=True)
        try:
            return fetch_arrow_table(con, "SELECT * FROM hot_data")
        finally:
            con.close()

    def delete_all_rows(self) -> None:
        """Delete all rows from the hot tier (after compaction)."""
        con = duckdb.connect(self._db_file)
        try:
            con.execute("DELETE FROM hot_data")
        finally:
            con.close()

    def get_row_count(self) -> int:
        """Get the number of rows in the hot tier."""
        con = duckdb.connect(self._db_file, read_only=True)
        try:
            result = con.execute("SELECT COUNT(*) AS cnt FROM hot_data")
            return result.fetchall()[0][0]
        finally:
            con.close()

    def get_size_bytes(self) -> int:
        """Get the on-disk size of the DuckDB file."""
        try:
            return os.path.getsize(self._db_file)
        except OSError:
            return 0

    def destroy(self) -> None:
        """Delete the DuckDB file and its directory."""
        import shutil

        try:
            shutil.rmtree(self._path, ignore_errors=True)
        except Exception as e:
            logger.warning(f"Failed to destroy hot tier at {self._path}: {e}")
