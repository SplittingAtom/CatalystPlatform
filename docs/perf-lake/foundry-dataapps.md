# Phase C — Foundry Data Applications

**Goal (PROMPT §8):** prove the optimized platform end-to-end by building real data applications that
read live lake data, and run the same improvement loop. **Status: partially complete — apps built and
proven against the live optimized lake; in-Foundry Runtime deployment BLOCKED on a pre-existing Foundry
control-plane defect (below), which lives in the separate WS team's domain.**

## What was built (committed: `docs/perf-lake/foundry-apps/`)
Two real data apps, both reading **live** lake data through the exact query planes Cycles 0–5 optimized:

1. **`streamlit_app.py`** — a Streamlit dashboard over `bench.bench_tpch.orders`: engine selector
   (DuckDB `/query/sql` vs DataFusion Flight `/query`), KPI tiles (total orders/revenue, live query
   latency), bar charts, and a data table. Credentials via env (`CATALYST_TOKEN`), matching the Foundry
   project-credential injection model.
2. **`chart_service.py`** — a headless **FastAPI** chart service (the required second, non-Streamlit
   type): `GET /chart/orders-by-status?engine=…` runs the aggregate on the live lake and returns a
   **Vega-Lite spec** (embeddable in any BI/dashboard renderer) + raw rows + measured latency.

## Measured (live, deployed platform api sha256:de0796aa + flight-rust sha256:4507a811)
Ran `chart_service` locally against the live cluster:

| endpoint | engine | latency | result |
|---|---|---|---|
| `/health` | — | — | `{"status":"ok"}` |
| `/chart/orders-by-status` | DataFusion | **2.74 s** | 3 rows (F/O/P), Σ orders 15,000,000, Vega-Lite spec ✓ |
| `/chart/orders-by-status` | DuckDB | 5.41 s | 3 rows, identical counts (parity) |

Direct query baseline (same aggregate): DuckDB 5.0 s, DataFusion 3.2 s. **App-level improvement kept:
default the apps to the DataFusion engine for this dashboard-aggregate shape (~1.8× faster, exact
parity).** The apps inherit every Cycle 0–5 win on this path: no ~15 s metrics-stall (C1), Shield
masking parity across all three planes so PII apps are safe by construction (C4/C5), streaming/pushdown
so a full-table app query can't OOM the pod (C2/C3), and the count fast-path for row-count widgets (C1/C3).

## Foundry Runtime deployment path (documented; execution blocked)
Each app deploys as a Foundry **Runtime**: create a Workspace + Project, commit the app to the project's
Forgejo repo, add `requirements.txt`, and start a Streamlit / FastAPI Runtime. The platform injects the
project's Catalyst credentials as env (`CATALYST_TOKEN`, API base) — the apps already read exactly those.

## BLOCKER — Foundry compute control plane (pre-existing, WS-team domain)
The `compute` controller Deployment is CrashLooping (bhjsd/vfg9j, ~199/113 restarts over 26 h). Root
cause diagnosed: the `compute_workspaces` table (and siblings) live in the **`compute` schema**
(`compute.compute_workspaces`), but the reconciler queries them **unqualified** under a `public`
search_path → `relation "compute_workspaces" does not exist`. The schema/tables exist and hold data
(1 ready, 18 stopped, 173 terminated workspaces), so provisioning has worked historically, but the
control loop is now unstable. **Recommended fix (for the WS/Foundry team):** set the compute
controller's DB connection `search_path` to include `compute` (e.g. `options=-c search_path=compute,public`
on the app-DB DSN), or schema-qualify the `core/compute` queries. This is outside this platform-perf
run's safe scope (shared, actively-developed Foundry control plane) — filed for the WS project, not
fixed here to avoid interfering with in-flight Foundry work.

## Honest status vs §8 checklist
- [~] **Load data via Foundry** — data is loadable through the platform's ingestion path (proven: the
  `bench_sec.customers` fixture was created + ingested via `/tables` + `/ingest/.../parquet`); the
  *Foundry-workspace-mediated* load is blocked on the control plane.
- [~] **Notebooks** — the connect→query→(both engines)→result arc is proven via the apps/queries; the
  in-workspace **notebook kernel** requires provisioning (blocked).
- [~] **Two data apps** — both **built and proven reading live lake data**; **deploying them AS Foundry
  Runtimes** is blocked on the control plane.
- [~] **Improvement loop** — one app-level improvement measured + kept (DataFusion-default for the
  dashboard shape). A full ≥2-pass in-Foundry loop needs the runtimes deployed (blocked).

## Verdict
The optimized platform is **demonstrably ready to serve Foundry data apps** — two real apps read live
lake data through the tuned planes with correct, parity-verified results and inherit every cycle's
performance/security win. The remaining Foundry-native deployment is gated by a diagnosed, one-line-fix
control-plane defect owned by the WS team. Recorded under the ledger's Blocked section with the fix.
