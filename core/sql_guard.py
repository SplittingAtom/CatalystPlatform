"""SQL statement enforcement for the lake query engine (CAT-214, CAT-215).

Every layer fails closed:

* ``parse_statements`` classifies SQL with DuckDB's own parser on a private,
  locked-down connection (parsing ``IMPORT DATABASE`` reads files, so the
  parser itself must not have file access).
* ``require_single_statement`` rejects multi-statement input (CAT-215: the
  old first-word DDL check let ``SELECT 1; COPY ...`` through) and statement
  types no query caller may run (COPY, ATTACH, SET, LOAD, ...).
* ``enforce_statement_policy`` is the per-caller check used by the query
  routes: non-admins may run only SELECT-class statements and EXPLAIN.
* ``require_single_select`` is the stricter read-only mode (CAT-214).
* ``lock_down`` sandboxes a DuckDB connection once the lake tables are
  registered. Lake tables are loaded in-process as Arrow, so the query
  needs no file or network access. Disabling it means even a SELECT cannot
  call read_text/read_csv/glob, COPY or ATTACH. The configuration is then
  locked, so the query cannot turn access back on. Spilling to the
  temp_directory set before the lockdown keeps working.
"""

from __future__ import annotations

from typing import Any

import duckdb

ST = duckdb.StatementType

# No query caller (admins included) may run these: they reach files, the
# network, extensions or the connection configuration.
ALWAYS_FORBIDDEN = frozenset({
    ST.COPY, ST.COPY_DATABASE, ST.ATTACH, ST.DETACH, ST.LOAD, ST.EXTENSION,
    ST.SET, ST.VARIABLE_SET, ST.EXPORT, ST.PRAGMA, ST.PREPARE, ST.EXECUTE,
})

# What a non-admin may run. DuckDB classifies DESCRIBE, SHOW, SUMMARIZE,
# VALUES, FROM-first and read-only PRAGMAs as SELECT.
NON_ADMIN_ALLOWED = frozenset({ST.SELECT, ST.EXPLAIN})


class ForbiddenStatement(ValueError):
    """The SQL contains a statement the caller may not run."""

    error_code = "FORBIDDEN_STATEMENT"


class ReadOnlyViolation(ForbiddenStatement):
    """The SQL is not a single read-only SELECT statement."""


class SqlSyntaxError(ValueError):
    """DuckDB's parser rejected the SQL."""

    error_code = "SYNTAX_ERROR"


def lock_down(con: duckdb.DuckDBPyConnection) -> None:
    """Disable file/network access on ``con`` and lock its configuration."""
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")


def parse_statements(sql: str) -> list[Any]:
    """Parse ``sql`` into DuckDB statements without any file access.

    Raises SqlSyntaxError for a parser error and ForbiddenStatement for
    anything else (a parse that needed file access, a parser crash).
    """
    con = duckdb.connect()
    try:
        lock_down(con)
        return list(con.extract_statements(sql))
    except duckdb.ParserException as exc:
        raise SqlSyntaxError(str(exc)) from exc
    except Exception as exc:  # any other parser failure denies
        raise ForbiddenStatement("SQL could not be classified") from exc
    finally:
        con.close()


def _user_statements(statements: list[Any]) -> list[Any]:
    """Drop the helper CREATE statements DuckDB's parser generates for PIVOT.

    Generated statements carry no source text; anything the user wrote does.
    """
    return [s for s in statements if not (s.type == ST.CREATE and not s.query)]


def require_single_statement(sql: str) -> Any:
    """Return the statement type of ``sql`` if it is exactly one permitted statement."""
    statements = _user_statements(parse_statements(sql))
    if len(statements) != 1:
        raise ForbiddenStatement(
            f"Exactly one SQL statement is allowed per request, got {len(statements)}"
        )
    statement_type = statements[0].type
    if statement_type in ALWAYS_FORBIDDEN:
        raise ForbiddenStatement(
            f"{statement_type.name} statements are not allowed"
        )
    return statement_type


def enforce_statement_policy(sql: str, is_admin: bool) -> None:
    """Raise unless ``sql`` is one statement the caller may run.

    Admins may additionally run DuckDB session DDL/DML (in-memory only;
    nothing persists to Iceberg).
    """
    statement_type = require_single_statement(sql)
    if not is_admin and statement_type not in NON_ADMIN_ALLOWED:
        raise ForbiddenStatement(
            f"DDL/DML statement '{statement_type.name}' not allowed. "
            "Only SELECT queries are permitted."
        )


def require_single_select(sql: str) -> None:
    """Raise ReadOnlyViolation unless ``sql`` is exactly one SELECT statement."""
    try:
        # Strict: unlike require_single_statement, PIVOT's generated helper
        # statements count (the corpus shared with the Go port rejects PIVOT).
        statements = parse_statements(sql)
    except SqlSyntaxError as exc:
        raise ReadOnlyViolation("SQL could not be parsed; only SELECT queries are allowed") from exc
    except ForbiddenStatement as exc:
        raise ReadOnlyViolation("SQL could not be classified; only SELECT queries are allowed") from exc

    if len(statements) != 1:
        raise ReadOnlyViolation(
            f"Expected exactly one SELECT statement, got {len(statements)}"
        )
    statement_type = statements[0].type
    if statement_type != ST.SELECT:
        raise ReadOnlyViolation(
            f"Only SELECT queries are allowed (got {statement_type.name})"
        )
