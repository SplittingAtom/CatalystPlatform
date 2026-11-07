"""SQL builders for the table profiler.

Every query follows the rules that keep profiling cheap on the shared engine:
it names its columns (so only those are read), mentions the table exactly once
(so the scan streams instead of loading the table into memory), and reads a
bounded basis. All of it is a single SELECT, which query_sql_readonly accepts.

There is deliberately no row filter. A WHERE on a large table makes the engine
read file after file looking for matches; a LIMIT-ed sample with a filter
OOM-killed the shared api pod (2026-10-16). An unfiltered LIMIT stops after the
first files.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

PART = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Rows read by the size probe: one more than the small-table limit.
SMALL_ROWS = 1_000_000


def quote(name: str) -> str:
    """A column name as a DuckDB identifier. Always quoted, so reserved words work."""
    return '"' + name.replace('"', '""') + '"'


def table_identifier(text: str) -> str:
    """Validate ``catalog.namespace.table``; raises ValueError otherwise."""
    parts = text.split(".")
    if len(parts) != 3 or not all(PART.fullmatch(p) for p in parts):
        raise ValueError("table must be catalog.namespace.table (letters, digits, underscores)")
    return text


@dataclass(frozen=True)
class Basis:
    """The rows every profiling query reads: the whole table or a bounded sample."""

    table: str
    limit: Optional[int] = None

    def source(self, columns: list[str]) -> str:
        cols = ", ".join(quote(c) for c in columns)
        sql = f"SELECT {cols} FROM {self.table}"
        if self.limit:
            sql += f" LIMIT {int(self.limit)}"
        return f"({sql})"


def probe(table: str, column: str) -> str:
    """Count rows, stopping one past the small-table limit."""
    return f"SELECT count(*) AS n FROM {Basis(table, SMALL_ROWS + 1).source([column])}"


def summarize(basis: Basis, columns: list[str]) -> str:
    return f"SUMMARIZE {basis.source(columns)}"


# Aggregates per check, in the order their results are read back. ``{c}`` is the
# quoted column. Each lands in the result as ``c<i>_<check>``.
CHECKS = {
    # Exact non-null count: SUMMARIZE rounds null % to two decimals.
    "base": {"nn": "count({c})"},
    # Cast first, so uuid and other string-like types work too.
    "string": {
        "numeric": "count(*) FILTER (WHERE TRY_CAST(CAST({c} AS VARCHAR) AS DOUBLE) IS NOT NULL)",
        "date": "count(*) FILTER (WHERE TRY_CAST(CAST({c} AS VARCHAR) AS DATE) IS NOT NULL)",
        "blank": "count(*) FILTER (WHERE trim(CAST({c} AS VARCHAR)) = '')",
        "len_min": "min(length(CAST({c} AS VARCHAR)))",
        "len_max": "max(length(CAST({c} AS VARCHAR)))",
    },
    "time": {"future": "count(*) FILTER (WHERE {c} > now())"},
    "tails": {"tails": "approx_quantile({c}, [0.01, 0.99])"},
    # Exact, which the bounded basis makes affordable.
    "key": {"dup": "count({c}) - count(DISTINCT {c})"},
    # Most frequent values with counts, in one pass (only for low-cardinality columns).
    "top": {"top": ("list_slice(list_sort(list_transform(map_entries(histogram({c})), "
                    "lambda e: {{'n': -(e.value::BIGINT), 'v': e.key::VARCHAR}})), 1, {k})")},
}


def checks(basis: Basis, plan: list[tuple[str, list[str]]], top_k: int = 5) -> str:
    """One SELECT running every planned check: ``plan`` is [(column, [check, ...])]."""
    parts = []
    for i, (name, kinds) in enumerate(plan):
        c = quote(name)
        for check in kinds:
            for field, template in CHECKS[check].items():
                parts.append(f"{template.format(c=c, k=int(top_k))} AS c{i}_{field}")
    return f"SELECT {', '.join(parts)} FROM {basis.source([name for name, _ in plan])}"
