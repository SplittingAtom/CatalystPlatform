"""Row-level filtering by SQL-text rewrite — NOT an enforcement mechanism.

Deprecated (CAT-216): DuckDB queries apply Shield row filters at table
registration (core.data_policies.enforcement). The regex rewrite below misses
comma joins and other shapes; kept only for legacy callers/tests.
"""

import re
from typing import Sequence

from core.data_policies.models import RowFilterDirective


def apply_row_filters(
    sql: str, directives: Sequence[RowFilterDirective]
) -> str:
    """Replace table references in SQL with filtered subqueries.

    For each directive, occurrences of the three-part table identifier after
    FROM or JOIN keywords are wrapped:

        catalog.namespace.table  -->  (SELECT * FROM catalog.namespace.table WHERE expr) AS __rf_alias

    Args:
        sql: Original SQL query.
        directives: Row filter directives from Shield evaluation.

    Returns:
        SQL with table references replaced by filtered subqueries.
    """
    if not directives:
        return sql

    result = sql
    for i, directive in enumerate(directives):
        table_id = directive.table
        alias = f"__rf_{i}"
        subquery = f"(SELECT * FROM {table_id} WHERE {directive.expression}) AS {alias}"

        # Replace table references after FROM and JOIN keywords.
        # Use a regex that matches the table identifier as a whole word after
        # FROM/JOIN (case-insensitive), preserving any existing alias.
        pattern = re.compile(
            r"(?i)"
            r"(?<=\b(?:FROM|JOIN)\s)"  # lookbehind for FROM/JOIN + space
            r"(?:" + re.escape(table_id) + r")"
            r"(?=\s|$|,|\))"  # followed by whitespace, end, comma, or paren
        )

        # The simple lookbehind won't work for variable-length patterns.
        # Use a capturing approach instead.
        pattern = re.compile(
            r"(?i)"
            r"(\bFROM\s+|\bJOIN\s+)"
            r"(" + re.escape(table_id) + r")"
            r"(?=\s|$|,|\))"
        )
        result = pattern.sub(r"\1" + subquery, result)

    return result
