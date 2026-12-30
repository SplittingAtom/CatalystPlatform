#!/usr/bin/env python3
"""Dual-engine query suite runner (Workstream E).

Runs an identical SQL suite against BOTH engines over the SAME Iceberg tables:
  - DuckDB   engine: Python API   POST {API}/query/sql       {"sql": ...}
  - DataFusion engine: rust-flight POST {FLIGHT}/query        {"sql": ...}
Both return {schema, data, row_count, execution_time_ms}.

For each query x engine: cold run + N warm runs. Records server execution_time_ms,
client wall time, row_count, and a cheap result fingerprint for cross-engine
correctness parity. Writes raw JSON + a markdown matrix to the results dir.

Immutable style: builds new result dicts; never mutates inputs.

Usage:
  .venv/bin/python scripts/bench-lake/engine_suite.py \
      --suite scripts/bench-lake/suites/smoke.json \
      --out docs/perf-lake/results/cycle-0/engine-smoke \
      --warm 3
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import sys
import time
import urllib.request
import urllib.error


def _login(api: str, email: str, password: str) -> str:
    body = json.dumps({"email": email, "password": password}).encode()
    req = urllib.request.Request(
        f"{api}/auth/login", data=body, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())["access_token"]


def _post_query(url: str, sql: str, token: str, timeout: int) -> tuple[dict, float]:
    """POST a query, return (parsed_json, wall_seconds). Raises on HTTP error.

    Handles HTTP 429 (rate limit, DuckDB /query/sql is 20/min/user) by waiting
    the Retry-After (or 4s) and retrying up to 3 times. The wait is excluded from
    the returned wall time so it does not pollute the measurement.
    """
    body = json.dumps({"sql": sql}).encode()
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
    )
    for attempt in range(4):
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                payload = json.loads(r.read())
            return payload, time.time() - t0
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 3:
                retry_after = e.headers.get("Retry-After")
                wait = float(retry_after) if retry_after and retry_after.isdigit() else 4.0
                time.sleep(wait + 0.5)
                continue
            raise
    raise RuntimeError("unreachable")


def _wait_for_health(api: str, timeout: int = 120) -> bool:
    """Poll GET {api}/health until it returns HTTP 200, up to `timeout` seconds.

    Called after a 5xx (an OOMKilled api pod returns 502/503 while it restarts;
    each restart is ~60-90s). Blocks the suite so one DuckDB OOM does not
    spuriously fail the queries that follow it. Returns True if healthy, False
    if it never recovered inside the window.
    """
    deadline = time.time() + timeout
    url = f"{api}/health"
    attempt = 0
    while time.time() < deadline:
        attempt += 1
        try:
            with urllib.request.urlopen(url, timeout=10) as r:
                if r.status == 200:
                    print(f"  [health] recovered after {attempt} poll(s)", flush=True)
                    return True
        except Exception:  # noqa: BLE001 - pod down/restarting; keep polling
            pass
        time.sleep(3.0)
    print(f"  [health] NOT healthy after {timeout}s", flush=True)
    return False


def _fingerprint(payload: dict) -> str:
    """Cheap order-insensitive-ish fingerprint of a result for parity checks.

    Uses row_count + sorted column names + a hash of stringified column data.
    Not a full row-diff, but flags divergence between engines deterministically.
    """
    data = payload.get("data", {})
    cols = sorted(data.keys())
    h = hashlib.sha256()
    h.update(str(payload.get("row_count", -1)).encode())
    for c in cols:
        h.update(b"|")
        h.update(c.encode())
        # sort values as strings so column order / minor float repr is stable
        vals = sorted(str(v) for v in data[c])
        for v in vals:
            h.update(b",")
            h.update(v.encode())
    return h.hexdigest()[:16]


def _run_one(url: str, sql: str, token: str, warm: int, timeout: int) -> dict:
    """Run a single query: 1 cold + `warm` warm runs. Returns a result dict."""
    try:
        cold_payload, cold_wall = _post_query(url, sql, token, timeout)
    except urllib.error.HTTPError as e:
        return {"error": f"HTTP {e.code}: {e.read()[:200].decode(errors='replace')}", "status": e.code}
    except Exception as e:  # noqa: BLE001 - report any failure, don't crash the suite
        # A timeout / connection reset from an OOMKilled pod has no HTTP status;
        # tag it 503 so the caller health-gates before the next query.
        return {"error": f"{type(e).__name__}: {str(e)[:200]}", "status": 503}

    warm_server: list[float] = []
    warm_wall: list[float] = []
    for _ in range(warm):
        try:
            p, w = _post_query(url, sql, token, timeout)
            warm_server.append(float(p.get("execution_time_ms", 0)))
            warm_wall.append(w * 1000.0)
        except urllib.error.HTTPError as e:
            return {"error": f"warm-run HTTP {e.code}", "status": e.code}
        except Exception as e:  # noqa: BLE001
            return {"error": f"warm-run {type(e).__name__}: {str(e)[:200]}", "status": 503}

    return {
        "row_count": cold_payload.get("row_count"),
        "fingerprint": _fingerprint(cold_payload),
        "cold_server_ms": float(cold_payload.get("execution_time_ms", 0)),
        "cold_wall_ms": cold_wall * 1000.0,
        "warm_server_ms_p50": statistics.median(warm_server) if warm_server else None,
        "warm_wall_ms_p50": statistics.median(warm_wall) if warm_wall else None,
        "warm_runs": warm,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", required=True, help="JSON file: [{name, sql, tags}]")
    ap.add_argument("--out", required=True, help="output path prefix (no extension)")
    ap.add_argument("--warm", type=int, default=3)
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument(
        "--engines",
        choices=["duckdb", "datafusion", "both"],
        default="both",
        help="which engine(s) to run (default both; run datafusion first while api is healthy)",
    )
    ap.add_argument(
        "--health-timeout",
        type=int,
        default=120,
        help="max seconds to wait for GET {api}/health==200 after a 5xx before continuing",
    )
    ap.add_argument("--api", default=os.environ.get("API", "https://catalyst-api.atom.splittingatom.io"))
    ap.add_argument("--flight", default=os.environ.get("FLIGHT_HTTP", "https://catalyst-flight.atom.splittingatom.io"))
    ap.add_argument("--email", default=os.environ.get("BENCH_EMAIL", "claude@splittingatom.com"))
    ap.add_argument("--password", default=os.environ.get("BENCH_PASSWORD") or os.environ.get("CATALYST_TEST_PASSWORD"))
    args = ap.parse_args()
    if not args.password:
        ap.error("set BENCH_PASSWORD or CATALYST_TEST_PASSWORD, or pass --password")

    with open(args.suite) as f:
        suite = json.load(f)

    token = _login(args.api, args.email, args.password)
    all_engines = {
        "duckdb": f"{args.api}/query/sql",
        "datafusion": f"{args.flight}/query",
    }
    if args.engines == "both":
        # datafusion first: it does not OOM the api pod, so it runs clean before
        # DuckDB starts triggering restarts.
        selected = ["datafusion", "duckdb"]
    else:
        selected = [args.engines]
    engines = {e: all_engines[e] for e in selected}
    print(f"[engine_suite] engines={selected} warm={args.warm}", flush=True)

    results = []
    for q in suite:
        name, sql = q["name"], q["sql"]
        row = {"name": name, "tags": q.get("tags", []), "sql": sql, "engines": {}}
        for eng, url in engines.items():
            print(f"[engine_suite] {name:28s} {eng:11s} ...", flush=True, end="")
            r = _run_one(url, sql, token, args.warm, args.timeout)
            row["engines"][eng] = r
            if "error" in r:
                print(f" ERR {r['error'][:80]}", flush=True)
                # A 5xx means the api pod (DuckDB path) OOMKilled/restarted, or the
                # rust engine cascaded off it. Wait for the pod to come back before
                # the next query so one OOM does not spuriously fail the rest.
                if int(r.get("status", 0)) >= 500:
                    ok = _wait_for_health(args.api, args.health_timeout)
                    row["engines"][eng]["health_recovered"] = ok
                    # token may have expired during a long restart; re-mint cheaply
                    try:
                        token = _login(args.api, args.email, args.password)
                    except Exception:  # noqa: BLE001 - next query will surface it
                        pass
            else:
                print(
                    f" cold={r['cold_server_ms']:.0f}ms warm_p50={r['warm_server_ms_p50']:.0f}ms rows={r['row_count']}",
                    flush=True,
                )
        # parity: compare fingerprints across engines that succeeded
        fps = {e: v.get("fingerprint") for e, v in row["engines"].items() if "error" not in v}
        row["parity_ok"] = len(set(fps.values())) <= 1 if len(fps) == 2 else None
        results.append(row)

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(f"{args.out}.json", "w") as f:
        json.dump({"suite": args.suite, "warm": args.warm, "results": results}, f, indent=2)

    # markdown matrix
    lines = [
        f"# Engine suite: {os.path.basename(args.suite)}",
        "",
        "| query | rows | duckdb cold/warm ms | datafusion cold/warm ms | parity |",
        "|---|---|---|---|---|",
    ]
    for row in results:
        d = row["engines"].get("duckdb", {})
        f_ = row["engines"].get("datafusion", {})
        def fmt(x):
            if not x:
                return "-"
            if "error" in x:
                return "ERR"
            return f"{x['cold_server_ms']:.0f}/{x['warm_server_ms_p50']:.0f}"
        parity = {True: "✓", False: "✗ MISMATCH", None: "-"}[row["parity_ok"]]
        rc = d.get("row_count", f_.get("row_count", "-"))
        lines.append(f"| {row['name']} | {rc} | {fmt(d)} | {fmt(f_)} | {parity} |")
    with open(f"{args.out}.md", "w") as f:
        f.write("\n".join(lines) + "\n")

    mismatches = [r["name"] for r in results if r["parity_ok"] is False]
    print(f"\n[engine_suite] wrote {args.out}.json / .md")
    if mismatches:
        print(f"[engine_suite] PARITY MISMATCHES: {mismatches}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
