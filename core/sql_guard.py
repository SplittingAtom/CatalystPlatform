"""Read-only SQL enforcement for the lake query engine (CAT-214).

Two independent layers, both fail closed:

* ``require_single_select`` classifies the SQL with DuckDB's own parser:
  exactly one statement, and that statement must be a SELECT. DuckDB
  treats DESCRIBE, SHOW, SUMMARIZE and read-only PRAGMAs as SELECTs, so
  those pass. Anything the parser rejects, or a parser failure, is a
  violation.
* ``lock_down`` sandboxes a DuckDB connection once the lake tables are
  registered. Lake tables are loaded in-process as Arrow, so the query
  needs no file or network access. Disabling it means even a SELECT cannot
  call read_text/read_csv/glob, COPY or ATTACH. The configuration is then
  locked, so the query cannot turn access back on. Spilling to the
  temp_directory set before the lockdown keeps working.
"""

from __future__ import annotations

import duckdb


class ReadOnlyViolation(ValueError):
    """The SQL is not a single read-only SELECT statement."""


def require_single_select(sql: str) -> None:
    """Raise ReadOnlyViolation unless ``sql`` is exactly one SELECT statement."""
    try:
        statements = duckdb.extract_statements(sql)
    except duckdb.ParserException as exc:
        raise ReadOnlyViolation("SQL could not be parsed; only SELECT queries are allowed") from exc
    except Exception as exc:  # any parser failure denies
        raise ReadOnlyViolation("SQL could not be classified; only SELECT queries are allowed") from exc

    if len(statements) != 1:
        raise ReadOnlyViolation(
            f"Expected exactly one SELECT statement, got {len(statements)}"
        )
    statement_type = statements[0].type
    if statement_type != duckdb.StatementType.SELECT:
        raise ReadOnlyViolation(
            f"Only SELECT queries are allowed (got {statement_type.name})"
        )


def lock_down(con: duckdb.DuckDBPyConnection) -> None:
    """Disable file/network access on ``con`` and lock its configuration."""
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")
