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


# ------------------------------------------------- settings introspection --
# L6: lock_configuration stops a query from changing settings, not from
# reading them. These functions/catalog views reveal the spill path,
# allowed_directories, memory limits, extension paths or secrets.
# ``query()`` runs SQL from a string, which the AST check cannot see into.
_DENIED_FUNCTIONS = frozenset({"current_setting", "query", "which_secret"})
_DENIED_RELATIONS = frozenset({"pg_settings"})
_DENIED_PREFIXES = ("duckdb_", "pragma_")
# Schema/catalog introspection callers legitimately use; it shows only what
# the connection holds (policy-applied relations behind lake-table views).
_ALLOWED_INTROSPECTION = frozenset({
    "duckdb_tables", "duckdb_columns", "duckdb_views", "duckdb_schemas",
    "duckdb_types", "duckdb_functions", "duckdb_keywords", "duckdb_constraints",
    "duckdb_indexes", "duckdb_sequences", "duckdb_dependencies", "pragma_table_info",
})


def _denied_name(name: str, denied: frozenset[str]) -> bool:
    name = name.lower()
    if name in _ALLOWED_INTROSPECTION:
        return False
    return name in denied or name.startswith(_DENIED_PREFIXES)


def _ast_names(node: Any, functions: set[str], relations: set[str]) -> None:
    """Collect called function names and unqualified relation names."""
    if isinstance(node, dict):
        if isinstance(node.get("function_name"), str):
            functions.add(node["function_name"])
        if node.get("type") == "BASE_TABLE" and node.get("catalog_name", "") in ("", "system", "temp"):
            relations.add(str(node.get("table_name", "")))
        for value in node.values():
            _ast_names(value, functions, relations)
    elif isinstance(node, list):
        for value in node:
            _ast_names(value, functions, relations)


def _token_names(con: duckdb.DuckDBPyConnection, sql: str) -> tuple[set[str], set[str]]:
    """Lexer fallback for statements json_serialize_sql cannot serialize
    (EXPLAIN, top-level PIVOT, DDL): an identifier followed by ``(`` is a
    call; any identifier may be a relation."""
    tokens = duckdb.tokenize(sql)
    texts = [
        sql[pos:(tokens[i + 1][0] if i + 1 < len(tokens) else len(sql))].strip()
        for i, (pos, _kind) in enumerate(tokens)
    ]
    word_kinds = (duckdb.token_type.identifier, duckdb.token_type.keyword)
    functions: set[str] = set()
    relations: set[str] = set()
    for i, (_pos, kind) in enumerate(tokens):
        if kind not in word_kinds:
            continue
        word = texts[i].strip('"')
        relations.add(word)
        if i + 1 < len(texts) and texts[i + 1].startswith("("):
            functions.add(word)
    return functions, relations


def _referenced_names(sql: str) -> tuple[set[str], set[str]]:
    import json

    con = duckdb.connect()
    try:
        lock_down(con)
        tree = json.loads(con.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
        if tree.get("error"):
            return _token_names(con, sql)
        functions: set[str] = set()
        relations: set[str] = set()
        _ast_names(tree.get("statements", []), functions, relations)
        return functions, relations
    finally:
        con.close()


def require_no_settings_introspection(sql: str) -> None:
    """Raise ForbiddenStatement if ``sql`` reads DuckDB settings (L6)."""
    try:
        functions, relations = _referenced_names(sql)
    except Exception as exc:  # unparseable input fails closed
        raise ForbiddenStatement("SQL could not be classified") from exc
    for name in sorted(functions):
        if _denied_name(name, _DENIED_FUNCTIONS):
            raise ForbiddenStatement(f"Function {name.lower()}() is not available in lake queries")
    for name in sorted(relations):
        if _denied_name(name, _DENIED_RELATIONS):
            raise ForbiddenStatement(f"{name.lower()} is not available in lake queries")
