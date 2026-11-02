#!/usr/bin/env python3
"""Profile one lake table through the Catalyst MCP server and print JSON.

Usage:
  profile_table.py catalog.namespace.table [--columns a,b,c] [--sample N]

Runs read-only queries one at a time with the agent's own API key (see
catalyst_mcp.py): a bounded size probe, then per batch of 8 columns one
SUMMARIZE and one combined checks query (string types, blanks, future dates,
percentiles, duplicate keys, top values). It prints the profile with
data-quality flags.

The platform allows each user 20 queries a minute and 200 an hour, shared with
the agent's own queries, so the run is paced and stays within a small budget.
The first timeout stops the run: a timed-out query keeps running on the server,
so adding more work is unsafe.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Optional

# The sibling modules load however the script is started (python3 -I drops its directory).
sys.path.insert(0, str(Path(__file__).resolve().parent))

import profile_sql as q  # noqa: E402
from catalyst_mcp import CatalystMcp, McpAuthError, McpError, McpTimeout  # noqa: E402
from profile_flags import CODE_MAX_DISTINCT, column_flags, is_key_candidate, kind  # noqa: E402

BATCH = 8
MAX_COLUMNS = 40
MAX_QUERIES = 12
TOP_K = 5
TOP_MAX_DISTINCT = 1_000
DEFAULT_SAMPLE, MAX_SAMPLE = 100_000, 500_000
UNIQUE_SHARE = 0.9
VALUE_CHARS = 40
RATE_LIMITED = 429
# 20 queries a minute per user: one every 3.5 s leaves room for the agent's own.
MIN_INTERVAL_S = 3.5
RATE_LIMIT_WAIT_S = 30
RATE_LIMIT_RETRIES = 2


def _short(value: Any) -> Any:
    if isinstance(value, str) and len(value) > VALUE_CHARS:
        return value[:VALUE_CHARS - 1] + "…"
    return value


def _rows(data: dict[str, list[Any]]) -> list[dict[str, Any]]:
    names = list(data)
    return [dict(zip(names, values)) for values in zip(*data.values())] if names else []


def _batches(items: list[Any]) -> list[list[Any]]:
    return [items[i:i + BATCH] for i in range(0, len(items), BATCH)]


class Runner:
    """Runs queries in sequence, paced; stops after a timeout or the budget."""

    def __init__(self, mcp: CatalystMcp, sleep=time.sleep, clock=time.monotonic):
        self._mcp, self._sleep, self._clock = mcp, sleep, clock
        self._started = clock()
        self._last: Optional[float] = None
        self.queries = 0
        self.errors: list[str] = []
        self.aborted: Optional[str] = None

    @property
    def elapsed_s(self) -> float:
        return round(self._clock() - self._started, 1)

    def _pace(self) -> None:
        if self._last is not None:
            wait = MIN_INTERVAL_S - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)
        self._last = self._clock()

    def _send(self, sql: str) -> dict[str, list[Any]]:
        for attempt in range(RATE_LIMIT_RETRIES + 1):
            self._pace()
            try:
                return self._mcp.sql(sql)
            except McpError as e:
                # A 429 means the query never ran, so waiting and resending is safe.
                if e.status != RATE_LIMITED or attempt == RATE_LIMIT_RETRIES:
                    raise
                self._sleep(RATE_LIMIT_WAIT_S)
        raise AssertionError("unreachable")

    def sql(self, purpose: str, sql: str) -> Optional[dict[str, list[Any]]]:
        if self.aborted:
            return None
        if self.queries >= MAX_QUERIES:
            self.aborted = f"query budget of {MAX_QUERIES} reached; rerun with --columns for the rest"
            return None
        self.queries += 1
        try:
            return self._send(sql)
        except McpAuthError:
            raise
        except McpTimeout as e:
            self.aborted = f"{purpose} timed out ({e}); later queries were skipped"
        except McpError as e:
            # A 403 here is one query denied by a data policy, not a bad key.
            if e.status == RATE_LIMITED:
                self.aborted = "query rate limit (20/min, 200/hour per user) still exceeded after waiting"
            else:
                self.errors.append(f"{purpose}: {e}")
        return None


def _schema(mcp: CatalystMcp, table: str) -> list[dict[str, Any]]:
    catalog, namespace, name = table.split(".")
    fields = mcp.call("describe_table", namespace=f"{catalog}.{namespace}", table_name=name).get("schema") or []
    return [{"name": f["name"], "type": str(f.get("type")), "kind": kind(str(f.get("type")))} for f in fields]


def _pick_columns(schema: list[dict[str, Any]], wanted: Optional[list[str]]) -> tuple[list[dict], list[dict]]:
    """→ (columns to profile, columns skipped with a reason)."""
    names = {c["name"] for c in schema}
    missing = [n for n in wanted or [] if n not in names]
    if missing:
        raise McpError(f"not in the table: {', '.join(missing)}")
    chosen, skipped = [], []
    for col in schema:
        if wanted and col["name"] not in wanted:
            continue
        if col["kind"] in ("nested", "binary"):
            skipped.append({"name": col["name"], "type": col["type"], "reason": f"{col['kind']} type"})
        elif len(chosen) >= MAX_COLUMNS:
            skipped.append({"name": col["name"], "type": col["type"], "reason": "column limit; rerun with --columns"})
        else:
            chosen.append(dict(col))
    return chosen, skipped


def _size(run: Runner, table: str, columns: list[dict], sample: int) -> Optional[dict]:
    """Bounded row-count probe → the scan basis, or None if the probe failed."""
    narrow = next((c for c in columns if c["kind"] in ("bool", "numeric", "time")), columns[0])
    data = run.sql("size probe", q.probe(table, narrow["name"]))
    if not data:
        return None
    n = int(data["n"][0])
    small = n <= q.SMALL_ROWS
    return {"basis": q.Basis(table, None if small else sample),
            "row_count": n if small else f"> {q.SMALL_ROWS:,}"}


def _summarize(run: Runner, basis: q.Basis, cols: list[dict]) -> None:
    by_name = {c["name"]: c for c in cols}
    for batch in _batches(cols):
        data = run.sql("summarize", q.summarize(basis, [c["name"] for c in batch]))
        for stats in _rows(data or {}):
            col = by_name.get(stats["column_name"])
            if col is None:
                continue
            null_pct = float(stats.get("null_percentage") or 0)
            col.update({
                "rows": stats.get("count"),
                "null_pct": round(null_pct, 2),
                "non_null": round((stats.get("count") or 0) * (1 - null_pct / 100)),
                "distinct_approx": stats.get("approx_unique"),
                **{k: _short(stats.get(k)) for k in ("min", "max", "avg", "std", "q25", "q50", "q75")},
            })


def _plan(col: dict) -> list[str]:
    """The checks worth running on one column, given its SUMMARIZE stats."""
    nn, distinct = col.get("non_null") or 0, col.get("distinct_approx") or 0
    plan = ["base"] + {"string": ["string"], "time": ["time"], "numeric": ["tails"]}.get(col["kind"], [])
    looks_unique = col["kind"] == "string" and nn > 1 and distinct >= UNIQUE_SHARE * nn
    if nn > 1 and (is_key_candidate(col["name"], col["kind"]) or looks_unique):
        plan.append("key")
    low_cardinality = col["kind"] in ("string", "bool") or (
        col["kind"] == "numeric" and distinct <= CODE_MAX_DISTINCT)
    if low_cardinality and 1 < distinct <= TOP_MAX_DISTINCT:
        plan.append("top")
    return plan


def _store(col: dict, row: dict[str, Any], i: int, plan: list[str]) -> None:
    get = lambda field: row.get(f"c{i}_{field}")  # noqa: E731
    nn, rows = get("nn"), col.get("rows")
    if nn is not None:
        col["non_null"] = nn
        if rows:
            col["null_pct"] = round(100 * (rows - nn) / rows, 4)
    if "string" in plan:
        col["string_checks"] = {"nn": nn, **{f: get(f) for f in q.CHECKS["string"]}}
    if "time" in plan:
        col["future_rows"] = get("future")
    if "tails" in plan:
        col["p01"], col["p99"] = (_short(v) for v in (get("tails") or [None, None]))
    if "key" in plan:
        col["duplicates"] = get("dup")
    if "top" in plan:
        col["top"] = [[_short(t["v"]), -int(t["n"])] for t in get("top") or []]


def _checks(run: Runner, basis: q.Basis, cols: list[dict]) -> None:
    planned = [(c, _plan(c)) for c in cols if c.get("rows") is not None]
    for batch in _batches(planned):
        data = run.sql("checks", q.checks(basis, [(c["name"], p) for c, p in batch], TOP_K))
        row = (_rows(data) or [None])[0] if data else None
        for i, (col, plan) in enumerate(batch if row else []):
            _store(col, row, i, plan)


def _basis_info(basis: q.Basis) -> dict[str, Any]:
    if not basis.limit:
        return {"kind": "full", "note": "whole table"}
    return {"kind": "sample", "rows_limit": basis.limit,
            "note": "first rows the scan returns; often the oldest files, not a random sample"}


def profile(mcp: CatalystMcp, table: str, wanted: Optional[list[str]], sample: int) -> dict:
    run = Runner(mcp)
    cols, skipped = _pick_columns(_schema(mcp, table), wanted)
    out: dict[str, Any] = {"table": table, "columns": cols, "not_profiled": skipped}
    size = _size(run, table, cols, sample) if cols else None
    if size:
        out["row_count"] = size["row_count"]
        out["basis"] = _basis_info(size["basis"])
        _summarize(run, size["basis"], cols)
        _checks(run, size["basis"], cols)
        for col in cols:
            col["flags"] = column_flags(col, col.get("rows") or 0)
    out.update({"queries": run.queries, "elapsed_s": run.elapsed_s,
                "aborted": run.aborted, "errors": run.errors})
    return out


def _args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Profile a Catalyst lake table over MCP.")
    p.add_argument("table", help="catalog.namespace.table")
    p.add_argument("--columns", help=f"comma-separated columns to profile (default: all, up to {MAX_COLUMNS})")
    p.add_argument("--sample", type=int, default=DEFAULT_SAMPLE,
                   help=f"rows read from tables over {q.SMALL_ROWS:,} rows (max {MAX_SAMPLE:,})")
    return p.parse_args(argv)


def main(argv: list[str]) -> int:
    args = _args(argv)
    try:
        table = q.table_identifier(args.table)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    if not 1_000 <= args.sample <= MAX_SAMPLE:
        print(f"--sample must be between 1,000 and {MAX_SAMPLE:,}", file=sys.stderr)
        return 2
    wanted = [c.strip() for c in args.columns.split(",") if c.strip()] if args.columns else None
    try:
        result = profile(CatalystMcp(), table, wanted, args.sample)
    except McpError as e:
        print(f"profile failed: {e}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
