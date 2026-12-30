"""Foundry data app — Streamlit dashboard over live Catalyst lake data.

Phase C artifact: proves the optimized platform (Cycles 0–5) serves a real data
application reading live lake data. Reads through the SAME optimized query paths
the cycles tuned — DuckDB `/query/sql` and DataFusion (Flight) `/query` — so it
benefits from: the metrics event-loop fix (no ~15s stalls), the count fast-path,
DuckDB single-table streaming (no OOM on big tables), and Shield masking parity
(PII masked identically on both engines).

Run locally against the live cluster:
    export CATALYST_TOKEN=$(curl -s -X POST \
      https://catalyst-api.atom.splittingatom.io/auth/login \
      -H 'Content-Type: application/json' \
      -d '{"email":"claude@splittingatom.com","password":"'"$CATALYST_TEST_PASSWORD"'"}' | jq -r .access_token)
    streamlit run streamlit_app.py

In Foundry: deploy as a Streamlit Runtime; the platform injects project
credentials as env vars (CATALYST_TOKEN / API base). See foundry-dataapps.md.
"""

import os
import time

import pandas as pd
import requests
import streamlit as st

API = os.environ.get("CATALYST_API", "https://catalyst-api.atom.splittingatom.io")
FLIGHT = os.environ.get("CATALYST_FLIGHT", "https://catalyst-flight.atom.splittingatom.io")
TOKEN = os.environ.get("CATALYST_TOKEN", "")

ENGINES = {
    "DuckDB (/query/sql)": f"{API}/query/sql",
    "DataFusion (Flight)": f"{FLIGHT}/query",
}


def run_query(sql: str, engine_url: str) -> tuple[pd.DataFrame, float]:
    """Execute SQL against the chosen engine; return (dataframe, elapsed_ms)."""
    if not TOKEN:
        raise RuntimeError("CATALYST_TOKEN is not set")
    t0 = time.perf_counter()
    resp = requests.post(
        engine_url,
        json={"sql": sql},
        headers={"Authorization": f"Bearer {TOKEN}"},
        timeout=120,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000
    resp.raise_for_status()
    body = resp.json()
    # Uniform columnar envelope: {"data": {col: [values]}, ...}
    return pd.DataFrame(body.get("data", {})), elapsed_ms


st.set_page_config(page_title="Catalyst Lake — Orders Dashboard", layout="wide")
st.title("Catalyst Lake — TPC-H Orders Dashboard")
st.caption("Live data from `bench.bench_tpch` via the optimized query plane.")

engine_label = st.sidebar.selectbox("Query engine", list(ENGINES))
engine_url = ENGINES[engine_label]

SQL_STATUS = (
    "SELECT o_orderstatus, count(*) AS orders, sum(o_totalprice) AS revenue "
    "FROM bench.bench_tpch.orders GROUP BY o_orderstatus ORDER BY o_orderstatus"
)

try:
    df, ms = run_query(SQL_STATUS, engine_url)
    c1, c2, c3 = st.columns(3)
    c1.metric("Total orders", f"{int(df['orders'].sum()):,}")
    c2.metric("Total revenue", f"${df['revenue'].sum():,.0f}")
    c3.metric("Query latency", f"{ms:,.0f} ms", help=f"{engine_label}")

    st.subheader("Orders by status")
    st.bar_chart(df.set_index("o_orderstatus")["orders"])
    st.subheader("Revenue by status")
    st.bar_chart(df.set_index("o_orderstatus")["revenue"])
    st.dataframe(df, use_container_width=True)
except Exception as exc:  # user-facing error, no secret leakage
    st.error(f"Query failed: {exc}")
