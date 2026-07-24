"""Foundry data app #2 — FastAPI chart service over live Catalyst lake data.

Phase C artifact (the second, non-Streamlit app type). A headless service that
queries the live lake through the optimized query plane and returns a Vega-Lite
chart spec (embeddable in any dashboard/BI tool) plus the raw rows. Demonstrates
the same optimized paths from a service (not a UI) shape.

Run:
    export CATALYST_TOKEN=...   # see streamlit_app.py
    uvicorn chart_service:app --host 0.0.0.0 --port 8600
    curl localhost:8600/health
    curl "localhost:8600/chart/orders-by-status?engine=datafusion" | jq .

In Foundry: deploy as a FastAPI Runtime; project credentials injected as env.
"""

import os
import time

import requests
from fastapi import FastAPI, HTTPException, Query

API = os.environ.get("CATALYST_API", "https://catalyst-api.atom.splittingatom.io")
FLIGHT = os.environ.get("CATALYST_FLIGHT", "https://catalyst-flight.atom.splittingatom.io")
TOKEN = os.environ.get("CATALYST_TOKEN", "")

app = FastAPI(title="Catalyst Lake Chart Service", version="1.0")

ENGINE_URLS = {"duckdb": f"{API}/query/sql", "datafusion": f"{FLIGHT}/query"}

SQL_ORDERS_BY_STATUS = (
    "SELECT o_orderstatus, count(*) AS orders, sum(o_totalprice) AS revenue "
    "FROM bench.bench_tpch.orders GROUP BY o_orderstatus ORDER BY o_orderstatus"
)


def _query(sql: str, engine: str) -> tuple[list[dict], float]:
    url = ENGINE_URLS.get(engine)
    if url is None:
        raise HTTPException(400, f"unknown engine '{engine}' (duckdb|datafusion)")
    if not TOKEN:
        raise HTTPException(503, "CATALYST_TOKEN not configured")
    t0 = time.perf_counter()
    try:
        resp = requests.post(
            url, json={"sql": sql}, headers={"Authorization": f"Bearer {TOKEN}"}, timeout=120
        )
    except requests.RequestException as exc:
        raise HTTPException(502, f"lake query transport error: {exc}")
    elapsed_ms = (time.perf_counter() - t0) * 1000
    if resp.status_code != 200:
        raise HTTPException(502, f"lake query failed ({resp.status_code})")
    cols = resp.json().get("data", {})
    n = len(next(iter(cols.values()), []))
    rows = [{c: cols[c][i] for c in cols} for i in range(n)]
    return rows, elapsed_ms


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "engines": list(ENGINE_URLS)}


@app.get("/chart/orders-by-status")
def orders_by_status(engine: str = Query("datafusion")) -> dict:
    rows, ms = _query(SQL_ORDERS_BY_STATUS, engine)
    # Vega-Lite spec — embeddable in any BI/dashboard renderer.
    spec = {
        "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
        "title": "Orders by status (live Catalyst lake)",
        "data": {"values": rows},
        "mark": "bar",
        "encoding": {
            "x": {"field": "o_orderstatus", "type": "nominal", "title": "Status"},
            "y": {"field": "orders", "type": "quantitative", "title": "Orders"},
            "tooltip": [{"field": "revenue", "type": "quantitative", "format": ",.0f"}],
        },
    }
    return {"engine": engine, "latency_ms": round(ms, 1), "rows": rows, "vega_lite": spec}
