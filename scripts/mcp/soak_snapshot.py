#!/usr/bin/env python3
"""One soak snapshot of the MCP cutover (CAT-233 / spec §9), from Prometheus.

    python3 -I scripts/mcp/soak_snapshot.py [--window 1d] [--prom http://192.168.1.80:30090]

Prints the §9 numbers for the window ending now:
- error rate: catalyst_mcp_errors_total{error_class=~"proxy|internal|upstream_5xx"}
  over catalyst_mcp_requests_total. Upstream 4xx, client mistakes and limit
  hits are excluded; the target is < 0.5 %.
- API p99 excluding /mcp (must stay unchanged against the pre-cutover baseline);
- 429s and 401s at the MCP HTTP layer, and throttled query slots;
- Go request volume by principal type, and Python /mcp residual traffic (Foundry
  pods that have not cycled yet, plus anything bypassing the ingress).
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
import urllib.request

ERROR_CLASSES = "proxy|internal|upstream_5xx"
ERROR_RATE_TARGET = 0.005

QUERIES = {
    "mcp_requests": 'sum(increase(catalyst_mcp_requests_total[{w}]))',
    "mcp_errors": 'sum(increase(catalyst_mcp_errors_total{{error_class=~"' + ERROR_CLASSES + '"}}[{w}]))',
    "mcp_errors_by_class": 'sum by (error_class)(increase(catalyst_mcp_errors_total[{w}]))',
    "mcp_requests_by_principal_type": 'sum by (principal_type)(increase(catalyst_mcp_requests_total[{w}]))',
    "mcp_http_rejections_by_code": 'sum by (code)(increase(catalyst_mcp_http_rejections_total[{w}]))',
    "mcp_upstream_p99_s": 'histogram_quantile(0.99, sum by (le)(rate(catalyst_mcp_upstream_duration_seconds_bucket[{w}])))',
    "api_p99_excl_mcp_s": 'histogram_quantile(0.99, sum by (le)(rate(catalyst_http_request_duration_seconds_bucket{{job="catalyst-api",endpoint!~"/mcp.*"}}[{w}])))',
    "python_mcp_requests": 'sum(increase(catalyst_http_request_duration_seconds_count{{job="catalyst-api",endpoint=~"/mcp.*"}}[{w}]))',
}


def query(prom: str, expr: str) -> list[dict]:
    url = f"{prom.rstrip('/')}/api/v1/query?" + urllib.parse.urlencode({"query": expr})
    with urllib.request.urlopen(url, timeout=30) as resp:
        body = json.load(resp)
    if body.get("status") != "success":
        raise RuntimeError(f"{expr}: {body.get('error')}")
    return body["data"]["result"]


def scalar(rows: list[dict]) -> float | None:
    return float(rows[0]["value"][1]) if rows else None


def labelled(rows: list[dict], label: str) -> dict[str, float]:
    return {r["metric"].get(label, "-"): round(float(r["value"][1]), 3) for r in rows}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--window", default="1d", help="PromQL range, e.g. 1h, 1d, 7d")
    ap.add_argument("--prom", default="http://192.168.1.80:30090")
    args = ap.parse_args()
    w = args.window
    raw = {name: query(args.prom, expr.format(w=w)) for name, expr in QUERIES.items()}

    requests = scalar(raw["mcp_requests"]) or 0.0
    errors = scalar(raw["mcp_errors"]) or 0.0
    rate = errors / requests if requests else None
    snapshot = {
        "window": w,
        "mcp_requests": round(requests, 1),
        "mcp_errors_counted": round(errors, 1),
        "error_rate": None if rate is None else round(rate, 5),
        "error_rate_ok": None if rate is None else rate < ERROR_RATE_TARGET,
        "mcp_errors_by_class": labelled(raw["mcp_errors_by_class"], "error_class"),
        "mcp_requests_by_principal_type": labelled(raw["mcp_requests_by_principal_type"], "principal_type"),
        "mcp_http_rejections_by_code": labelled(raw["mcp_http_rejections_by_code"], "code"),
        "mcp_upstream_p99_s": scalar(raw["mcp_upstream_p99_s"]),
        "api_p99_excl_mcp_s": scalar(raw["api_p99_excl_mcp_s"]),
        "python_mcp_requests": round(scalar(raw["python_mcp_requests"]) or 0.0, 1),
    }
    print(json.dumps(snapshot, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
