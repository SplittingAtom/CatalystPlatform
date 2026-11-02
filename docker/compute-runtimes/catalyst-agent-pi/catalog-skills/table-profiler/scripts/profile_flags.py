"""Column classification and data-quality flags for the table profiler.

Pure functions over the numbers the queries returned. A flag is a lead for the
agent to check, not a verdict.
"""

from __future__ import annotations

import re
from typing import Any, Optional

NESTED = ("struct", "list", "map")
NUMERIC = ("int", "long", "float", "double", "decimal")
TIME = ("date", "timestamp")
KEY_NAME = re.compile(r"(^id$|_id$|_key$)")
MEASURE_NAME = re.compile(r"(amount|price|cost|count|qty|quantity|age|duration|total)")
# A value this many p01–p99 spans past either end looks like a sentinel or an error.
OUTLIER_SPANS = 3
MOSTLY_NULL_PCT = 50.0
TYPE_SUSPECT_SHARE = 0.95
BLANK_SHARE = 0.01
UNIQUE_SHARE = 0.9
# Numbers with this few distinct values are codes or small counts, not measurements.
CODE_MAX_DISTINCT = 20


def kind(iceberg_type: str) -> str:
    """Iceberg type → nested | binary | bool | numeric | time | clock | string."""
    t = iceberg_type.lower()
    if t.startswith(NESTED):
        return "nested"
    if t.startswith(("binary", "fixed")):
        return "binary"
    if t == "boolean":
        return "bool"
    if t.startswith(NUMERIC):
        return "numeric"
    if t.startswith(TIME):
        return "time"
    if t == "time":
        return "clock"  # time of day: no future-date check
    return "string"


def is_key_candidate(name: str, column_kind: str) -> bool:
    return column_kind in ("string", "numeric") and bool(KEY_NAME.search(name.lower()))


def _num(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _outlier(stats: dict[str, Any]) -> bool:
    """Min or max far outside the 1st–99th percentile range (long tails alone don't count)."""
    p01, p99 = _num(stats.get("p01")), _num(stats.get("p99"))
    lo, hi = _num(stats.get("min")), _num(stats.get("max"))
    if None in (p01, p99, lo, hi) or p99 <= p01:
        return False
    reach = OUTLIER_SPANS * (p99 - p01)
    return hi > p99 + reach or lo < p01 - reach


def _string_flags(checks: dict[str, Any], rows: int) -> list[str]:
    flags = []
    nonblank = (checks.get("nn") or 0) - (checks.get("blank") or 0)
    if nonblank > 0 and max(checks.get("numeric") or 0, checks.get("date") or 0) >= TYPE_SUSPECT_SHARE * nonblank:
        flags.append("TYPE_SUSPECT")
    if rows and (checks.get("blank") or 0) > BLANK_SHARE * rows:
        flags.append("BLANK_STRINGS")
    return flags


def column_flags(col: dict[str, Any], rows: int) -> list[str]:
    """Flags for one profiled column (see the skill's flag table)."""
    null_pct = _num(col.get("null_pct"))
    distinct = col.get("distinct_approx")
    nn = col.get("non_null") or 0
    flags: list[str] = []
    if col.get("rows") and nn == 0:
        return ["EMPTY"]
    if null_pct is not None and null_pct > MOSTLY_NULL_PCT:
        flags.append("MOSTLY_NULL")
    if distinct == 1 and nn > 1:
        flags.append("CONSTANT")
    dup = col.get("duplicates")
    if dup is not None and nn:
        if dup == 0 and nn > 1:
            flags.append("LIKELY_KEY")
        elif dup > 0 and (nn - dup) >= UNIQUE_SHARE * nn:
            flags.append("DUPLICATE_KEY")
    if col.get("kind") == "numeric":
        if (distinct or 0) > CODE_MAX_DISTINCT and _outlier(col):
            flags.append("OUTLIERS")
        lo = _num(col.get("min"))
        if lo is not None and lo < 0 and MEASURE_NAME.search(col["name"].lower()):
            flags.append("NEGATIVE")
    if col.get("string_checks"):
        flags += _string_flags(col["string_checks"], rows)
    if (col.get("future_rows") or 0) > 0:
        flags.append("FUTURE_DATES")
    return flags
