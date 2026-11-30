#!/usr/bin/env python3
"""Summarize a CAT-263 concurrency results directory into a markdown table.

Usage: summarize-concurrency.py docs/query-scale-out/results/<label> [--compare <other_label_dir>]
"""

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

COMBOS = ["datafusion-light", "datafusion-heavy", "duckdb-light", "duckdb-heavy"]


def saturation(rows):
    """Lowest step where p95 >= 2x the 1-VU p95 or failures > 1%."""
    base = rows[0].get("p95_ms") or 0
    for r in rows:
        if (r.get("failed_rate") or 0) > 0.01 or (base and (r.get("p95_ms") or 0) >= 2 * base):
            return r
    return rows[-1]


def cluster_summary(path):
    pods = defaultdict(lambda: {"cpu": 0, "mem": 0, "r0": None, "r1": None, "reasons": set(), "node": ""})
    if not path.exists():
        return {}
    with path.open() as fh:
        for row in csv.DictReader(fh):
            p = pods[row["pod"]]
            p["node"] = row["node"]
            p["cpu"] = max(p["cpu"], int(row["cpu_m"] or 0))
            p["mem"] = max(p["mem"], int(row["mem_mi"] or 0))
            restarts = int(row["restarts"] or 0)
            p["r0"] = restarts if p["r0"] is None else p["r0"]
            p["r1"] = restarts
            if row["last_reason"]:
                p["reasons"].add(row["last_reason"])
    return pods


def fmt_ms(v):
    return "-" if v is None else f"{v:,.0f}"


def render(d: Path, compare: Path | None) -> str:
    out = [f"## Results: `{d.name}`", ""]
    other = {}
    if compare:
        for c in COMBOS:
            f = compare / f"{c}.json"
            if f.exists():
                other[c] = json.loads(f.read_text())
    for combo in COMBOS:
        f = d / f"{combo}.json"
        if not f.exists():
            continue
        rep = json.loads(f.read_text())
        rows = rep["rows"]
        sat = saturation(rows)
        out += [f"### {combo}", "",
                "| VUs | req/s | p50 ms | p95 ms | p99 ms | fail % | 429 | 5xx | timeout |"
                + (" req/s vs " + compare.name + " |" if combo in other else ""),
                "|---:|---:|---:|---:|---:|---:|---:|---:|---:|" + ("---:|" if combo in other else "")]
        for r in rows:
            line = (f"| {r['vus']} | {r['req_per_s']:.2f} | {fmt_ms(r['p50_ms'])} | {fmt_ms(r['p95_ms'])} | "
                    f"{fmt_ms(r['p99_ms'])} | {100 * (r['failed_rate'] or 0):.1f} | {r['err_429']} | "
                    f"{r['err_5xx']} | {r['err_timeout']} |")
            if combo in other:
                prev = next((x for x in other[combo]["rows"] if x["vus"] == r["vus"]), None)
                if prev and prev["req_per_s"]:
                    line += f" {r['req_per_s'] / prev['req_per_s']:.2f}× |"
                else:
                    line += " - |"
            out.append(line)
        out += ["", f"Saturation: **{sat['vus']} VUs @ {sat['req_per_s']:.2f} req/s** "
                f"(p95 {fmt_ms(sat['p95_ms'])} ms). Peak: {max(r['req_per_s'] for r in rows):.2f} req/s.", ""]
        pods = cluster_summary(d / f"{combo}-cluster.csv")
        if pods:
            out += ["| pod | node | max CPU m | max mem Mi | restarts | last termination |",
                    "|---|---|---:|---:|---|---|"]
            for name, p in sorted(pods.items()):
                out.append(f"| {name} | {p['node']} | {p['cpu']} | {p['mem']} | {p['r0']}→{p['r1']} | "
                           f"{','.join(sorted(p['reasons'])) or '-'} |")
            out.append("")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("results_dir", type=Path)
    ap.add_argument("--compare", type=Path)
    args = ap.parse_args()
    print(render(args.results_dir, args.compare))


if __name__ == "__main__":
    main()
