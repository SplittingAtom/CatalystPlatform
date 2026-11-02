"""Differential check: Go read-only classifier vs core/sql_guard.py (DuckDB).

Run before changing mcp/internal/sqlguard (CAT-221). Generates inputs from the
shared corpus by mutation and from a lexer-hostile alphabet, asks the Go
classifier for verdicts, and reports any input Go accepts that DuckDB parses
as a non-SELECT or as several statements ("dangerous"). Go accepting a
DuckDB *parse error* is harmless (nothing executes) and only counted.

    .venv/bin/python scripts/mcp/sqlguard_differential.py --n 100000

Needs the Python deps (duckdb, pyyaml) and Go (GOTOOLCHAIN from mcp/go.mod).
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from core.sql_guard import ReadOnlyViolation, require_single_select  # noqa: E402

FRAGMENTS = [
    ";", "; DROP TABLE t", "'", "''", '"', "E'\\'", "E'\\\\'", "--", "\n", "\r", "/*", "*/", "/* x */",
    "-- x\n", "-- x\r", "$$", "$1", "SELECT 1", "WITH a AS (SELECT 1)", "INSERT INTO t VALUES (1)",
    "DELETE FROM t", "COPY t TO 'x'", "(", ")", "PIVOT t ON a", "UNION SELECT 2", "\\", "e'", "x'",
    "SET x=1", "ATTACH 'y'", "`", ";", " ", "SELECT", "FROM t", "WHERE 1=1", "'a;b'", '"a;b"',
    "U&'x'", "B'01'", "N'x'", "CALL f()", "update", '"update"', "DESCRIBE t", "TABLE t", "\x0b",
    "\x0c", " ", "\u0085", " ", "﻿", "·", "·E'\\'", "\U0001F600",
    "/* /* */", "/* ' */", '/* " */', "*/ '", "\x00", "E", "'\\'", "́",
]
ALPHABET = ["/", "*", "'", '"', ";", "-", "\r", "\n", "\\", "E", "e", " ", "·", "x", "1", "(", ")", "$", "`"]


def mutations(corpus: list[str], n: int, rng: random.Random) -> set[str]:
    out = set(corpus)
    while len(out) < n:
        s = rng.choice(corpus)
        for _ in range(rng.randint(1, 4)):
            pos = rng.randint(0, len(s))
            op = rng.random()
            if op < 0.6:
                s = s[:pos] + rng.choice(FRAGMENTS) + s[pos:]
            elif op < 0.8 and len(s) > 1:
                s = s[:pos] + s[rng.randint(pos, len(s)):]
            else:
                s += rng.choice(FRAGMENTS)
        out.add(s)
    return out


def hostile(n: int, rng: random.Random) -> set[str]:
    out: set[str] = set()
    tails = ["; DROP TABLE t", " DROP TABLE t", "; DROP TABLE t; --", "; DROP TABLE t; --'", '; DROP TABLE t; --"', ""]
    while len(out) < n:
        mid = "".join(rng.choice(ALPHABET) for _ in range(rng.randint(1, 14)))
        out.add("SELECT 1 " + mid + rng.choice(tails) + rng.choice(["", "'", '"', "*/", "\n"]))
    return out


def go_verdicts(inputs: list[str]) -> dict[str, bool]:
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp, "in.json"), Path(tmp, "out.json")
        src.write_text(json.dumps(inputs))
        env = {**os.environ, "SQLGUARD_DIFF_IN": str(src), "SQLGUARD_DIFF_OUT": str(dst)}
        subprocess.run(
            ["go", "test", "-count=1", "-run", "TestDifferentialDump", "./internal/sqlguard/"],
            cwd=ROOT / "mcp", env=env, check=True, capture_output=True,
        )
        return json.loads(dst.read_text())


def duckdb_reason(sql: str) -> str | None:
    """None when DuckDB accepts; 'parse' or 'dangerous' otherwise."""
    try:
        require_single_select(sql)
        return None
    except ReadOnlyViolation as exc:
        msg = str(exc)
        return "parse" if ("could not be parsed" in msg or "could not be classified" in msg) else "dangerous"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=100_000, help="inputs per generator")
    parser.add_argument("--seed", type=int, default=221)
    args = parser.parse_args()
    rng = random.Random(args.seed)
    corpus = [c["sql"] for c in yaml.safe_load((ROOT / "tests/sql_guard_corpus.yaml").read_text())["cases"]]
    failures = 0
    for name, inputs in (("mutation", mutations(corpus, args.n, rng)), ("hostile", hostile(args.n, rng))):
        verdicts = go_verdicts(sorted(inputs))
        counts = {"agree": 0, "go_stricter": 0, "parse": 0, "dangerous": 0}
        dangerous = []
        for sql, go_ok in verdicts.items():
            reason = duckdb_reason(sql)
            if go_ok and reason:
                counts[reason] += 1
                if reason == "dangerous":
                    dangerous.append(sql)
            elif not go_ok and reason is None:
                counts["go_stricter"] += 1
            else:
                counts["agree"] += 1
        print(f"{name}: inputs={len(verdicts)} {counts}")
        for sql in dangerous[:20]:
            print("  DANGEROUS:", repr(sql))
        failures += len(dangerous)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
