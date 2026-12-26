#!/usr/bin/env python3
"""SQL best-practice benchmark harness for the Catalyst lake.

Runs named SQL variants per use case against /query/sql with an explicit
engine, records latency / status / rows / routed engine to JSONL, and prints
a per-case comparison table.

Usage:
  bench.py run CASES.py [--only PREFIX] [--reps N] [--engine duckdb|datafusion|auto|both]
  bench.py report results.jsonl
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request

API = os.getenv("CATALYST_API_URL", "https://catalyst-api.atom.splittingatom.io")
HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = os.path.join(HERE, ".token")
TIMEOUT_S = 150
PACE_S = float(os.getenv("BENCH_PACE_S", "0.5"))


_TOK = {"v": None, "exp": 0.0}


def _token() -> str:
    """JWT for the bench principal (rate-limit override); re-login near expiry."""
    if _TOK["v"] and time.time() < _TOK["exp"] - 120:
        return _TOK["v"]
    body = json.dumps({"email": os.getenv("BENCH_EMAIL", "claude@splittingatom.com"),
                       "password": os.environ["BENCH_PASSWORD"]}).encode()
    req = urllib.request.Request(API + "/auth/login", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        d = json.loads(resp.read())
    _TOK.update(v=d["access_token"], exp=time.time() + int(d.get("expires_in", 3600)))
    with open(TOKEN_FILE, "w") as fh:
        fh.write(d["access_token"])
    return _TOK["v"]


def run_sql(sql: str, engine: str, endpoint: str = "/query/sql", extra: dict | None = None) -> dict:
    body = {"sql": sql} if endpoint == "/query/ctas" else {"sql": sql, "read_only": True}
    if engine != "default":
        body["engine"] = engine
    if extra:
        body.update(extra)
    req = urllib.request.Request(
        API + endpoint,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {_token()}", "Content-Type": "application/json"},
        method="POST",
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            payload = json.loads(resp.read() or b"{}")
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read()[:600]
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {"detail": raw.decode(errors="replace")}
        status = exc.code
    except Exception as exc:  # timeout, connection reset
        payload = {"detail": f"{type(exc).__name__}: {exc}"}
        status = 0
    wall_ms = (time.perf_counter() - started) * 1000
    return {
        "status": status,
        "wall_ms": round(wall_ms, 1),
        "engine_ms": payload.get("execution_time_ms"),
        "rows": payload.get("row_count", payload.get("rows_written")),
        "engine": payload.get("engine"),
        "routed": payload.get("routed_reason"),
        "error": None if status == 200 else str(payload.get("detail") or payload)[:300],
        "sample": _sample(payload) if status == 200 else None,
    }


def _sample(payload: dict) -> str:
    data = payload.get("data") or {}
    cols = list(data)[:4]
    if not cols:
        return ""
    first = {c: (data[c][0] if data[c] else None) for c in cols}
    return json.dumps(first, default=str)[:160]


def load_cases(path: str):
    spec = importlib.util.spec_from_file_location("cases", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.CASES


def cmd_run(args) -> None:
    cases = load_cases(args.cases)
    out = os.path.join(HERE, args.out)
    with open(out, "a") as fh:
        for case in cases:
            cid = case["id"]
            if args.only and not any(cid.startswith(p) for p in args.only.split(",")):
                continue
            engines = case.get("engines") or (
                ["duckdb", "datafusion"] if args.engine == "both" else [args.engine]
            )
            reps = case.get("reps", args.reps)
            for engine in engines:
                for i in range(reps):
                    res = run_sql(case["sql"], engine, case.get("endpoint", "/query/sql"), case.get("extra"))
                    rec = {"ts": time.time(), "case": cid, "variant_engine": engine, "rep": i,
                           "note": case.get("note", ""), **res}
                    fh.write(json.dumps(rec) + "\n")
                    fh.flush()
                    flag = "OK " if res["status"] == 200 else f"E{res['status']}"
                    print(f"{flag} {cid:<40} {engine:<10} rep{i} wall={res['wall_ms']:>9.0f}ms "
                          f"eng={res['engine_ms']} rows={res['rows']} -> {res['engine']}/{res['routed']} "
                          f"{(res['error'] or res['sample'] or '')[:140]}", flush=True)
                    if res["status"] != 200 and not case.get("retry_errors"):
                        break  # don't hammer a failing variant
                    time.sleep(PACE_S)


def cmd_report(args) -> None:
    rows = [json.loads(l) for l in open(args.results)]
    groups: dict = {}
    for r in rows:
        if args.only and not any(r["case"].startswith(p) for p in args.only.split(",")):
            continue
        groups.setdefault((r["case"], r["variant_engine"]), []).append(r)
    print(f"| case | engine | n | ok | median ms | min ms | rows | note/error |")
    print("|---|---|---|---|---|---|---|---|")
    for (cid, eng), rs in sorted(groups.items()):
        ok = [r for r in rs if r["status"] == 200]
        # drop the first rep (cold cache) when we have >=3 successful reps
        warm = ok[1:] if len(ok) >= 3 else ok
        med = statistics.median(r["wall_ms"] for r in warm) if warm else None
        mn = min((r["wall_ms"] for r in ok), default=None)
        err = next((r["error"] for r in rs if r["error"]), "")
        print(f"| {cid} | {eng} | {len(rs)} | {len(ok)} | {med and round(med)} | {mn and round(mn)} | "
              f"{ok[0]['rows'] if ok else ''} | {(err or rs[0].get('note',''))[:90]} |")


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("cases")
    r.add_argument("--only")
    r.add_argument("--reps", type=int, default=3)
    r.add_argument("--engine", default="both")
    r.add_argument("--out", default="results.jsonl")
    r.set_defaults(fn=cmd_run)
    rp = sub.add_parser("report")
    rp.add_argument("results")
    rp.add_argument("--only")
    rp.set_defaults(fn=cmd_report)
    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
