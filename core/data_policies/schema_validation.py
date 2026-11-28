"""Validate Shield policy column references against Iceberg table schemas (CAT-95).

A row-filter expression or masking column that names a column missing from a
table the policy matches makes every non-admin query on that table fail with a
binder error. Admin queries bypass policies, so the breakage is invisible
until a keyed user queries. These helpers are pure (schema access is injected)
so the same logic serves create/update validation and the stale-policy report.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

import duckdb

_SCALAR_PLACEHOLDER = re.compile(r"\$\{user\.(?:id|email)\}")
_LIST_PLACEHOLDER = "${user.groups}"

# A callable returning the column names of a table identifier.
SchemaLookup = Callable[[str], Sequence[str]]


class PolicyColumnError(ValueError):
    """Policy references columns that do not exist on tables it matches."""

    def __init__(self, problems: Mapping[str, list[str]], message: str | None = None):
        self.problems = {t: list(c) for t, c in problems.items()}
        super().__init__(message or self._describe())

    def _describe(self) -> str:
        parts = [f"{t}: {', '.join(cols)}" for t, cols in sorted(self.problems.items())]
        return "Policy references column(s) not present in the table schema (" + "; ".join(parts) + ")"


def match_pattern(pattern: str, value: str) -> bool:
    """Mirror shield/engine/matcher.go: '*', 'prefix*', else exact (case-insensitive)."""
    p, v = pattern.lower(), value.lower()
    if p == "*":
        return True
    if p.endswith("*"):
        return v.startswith(p[:-1])
    return p == v


def _collect_column_refs(node: Any, out: set[str]) -> None:
    if isinstance(node, dict):
        node_type = node.get("type")
        if not isinstance(node_type, str):
            node_type = None  # e.g. a CAST target type object
        if node_type == "SUBQUERY":
            # The inner SELECT's columns belong to other tables; only the
            # outer operand (``child``, e.g. the left side of IN) is ours.
            _collect_column_refs(node.get("child"), out)
            return
        if node_type == "COLUMN_REF" and node.get("column_names"):
            out.add(str(node["column_names"][-1]).lower())
        for value in node.values():
            _collect_column_refs(value, out)
    elif isinstance(node, list):
        for item in node:
            _collect_column_refs(item, out)


def extract_filter_columns(expression: str) -> set[str]:
    """Lower-cased column identifiers referenced by a row-filter expression.

    Parsed with DuckDB's own parser (the engine that executes the filter).
    Raises ValueError if the expression does not parse.
    """
    sql = _SCALAR_PLACEHOLDER.sub("''", expression).replace(_LIST_PLACEHOLDER, "('')")
    conn = duckdb.connect(":memory:")
    try:
        raw = conn.execute(
            "SELECT json_serialize_sql(?)", [f"SELECT * FROM t WHERE {sql}"]
        ).fetchone()[0]
    finally:
        conn.close()
    doc = json.loads(raw)
    if doc.get("error"):
        raise ValueError(f"filter_expression is not valid SQL: {doc.get('error_message', 'parse error')}")
    columns: set[str] = set()
    _collect_column_refs(doc.get("statements", []), columns)
    return columns


def policy_column_refs(
    policy_type: str, masking_columns: Iterable[str], filter_expression: str | None
) -> set[str]:
    """All column names (lower-cased) a policy depends on."""
    if policy_type == "masking":
        return {c.lower() for c in masking_columns}
    if policy_type == "row_filter" and filter_expression:
        return extract_filter_columns(filter_expression)
    return set()


def _matching_tables(catalog: str, namespace: str, table: str, tables: Iterable[str]) -> list[str]:
    matched = []
    for ident in tables:
        parts = ident.split(".")
        if len(parts) != 3:
            continue
        if (match_pattern(catalog, parts[0]) and match_pattern(namespace, parts[1])
                and match_pattern(table, parts[2])):
            matched.append(ident)
    return sorted(matched)


def _missing_by_table(
    refs: set[str], tables: Iterable[str], schema_of: SchemaLookup
) -> dict[str, list[str]]:
    problems: dict[str, list[str]] = {}
    for ident in tables:
        have = {c.lower() for c in schema_of(ident)}
        missing = sorted(refs - have)
        if missing:
            problems[ident] = missing
    return problems


def validate_policy_columns(
    policy_type: str,
    catalog_pattern: str,
    namespace_pattern: str,
    table_pattern: str,
    masking_columns: Iterable[str],
    filter_expression: str | None,
    all_tables: Iterable[str],
    schema_of: SchemaLookup,
) -> None:
    """Raise PolicyColumnError if a referenced column is missing on any matched table."""
    try:
        refs = policy_column_refs(policy_type, masking_columns, filter_expression)
    except ValueError as exc:
        raise PolicyColumnError({}, str(exc)) from exc
    if not refs:
        return
    matched = _matching_tables(catalog_pattern, namespace_pattern, table_pattern, all_tables)
    problems = _missing_by_table(refs, matched, schema_of)
    if problems:
        raise PolicyColumnError(problems)


def find_stale_policies(
    policies: Iterable[Mapping[str, Any]],
    all_tables: Iterable[str],
    schema_of: SchemaLookup,
) -> list[dict[str, Any]]:
    """Enabled policies whose column references no longer match the schema (read-only)."""
    tables = list(all_tables)
    stale: list[dict[str, Any]] = []
    for p in policies:
        if not p.get("is_enabled", True):
            continue
        try:
            validate_policy_columns(
                p.get("policy_type", "access"), p.get("catalog_pattern", "*"),
                p.get("namespace_pattern", "*"), p.get("table_pattern", "*"),
                p.get("masking_columns") or [], p.get("filter_expression"),
                tables, schema_of,
            )
        except PolicyColumnError as exc:
            stale.append({
                "policy_id": p["id"], "name": p.get("name", ""),
                "policy_type": p.get("policy_type"),
                "problems": exc.problems, "message": str(exc),
            })
    return stale
