# Cycle 0 — Environment & Ground Truth
Recorded @ perf/lake-cycle-0, cold start 2026-07-23.

## Platform reachability
- API healthy via public ingress: `https://catalyst-api.atom.splittingatom.io/health` → app_db, catalog_db, valkey all healthy (valkey 7.2.4).
- **Auth enforcement is ON**: `/config/v2/flags/auth_enabled`, `/v1/catalyst/namespaces`, `/health/build` all return `{"detail":"Not authenticated"}` unauthenticated. → We measure with enforcement ON (per §4.8).
- Login works: `POST /auth/login {email,password}` for `claude@splittingatom.com` (password not recorded) returns a JWT `access_token`. Use `Authorization: Bearer <jwt>` for load tests.
- RUST_FLIGHT_ENABLED defaults `true` (config/settings.py:402). Flight URL via `RustFlightConfig.flight_url` (settings.py:420). DataFusion engine reachable at `https://catalyst-flight.atom.splittingatom.io` (HTTP) + gRPC :8816 in-cluster.

## Local tooling (harness host = this macOS machine)
- PRESENT: `k6`, `hey`, `node`, `npm`, `python3` (homebrew), `jq`, `curl`.
- `.venv/bin/python` has the data stack: **duckdb 1.5.3, polars 1.41.2, pyarrow 24.0.0, pyiceberg 0.11.1**. → Use `.venv/bin/python` for dataset generation (TPC-H via duckdb ext) + the dual-engine query suite (duckdb local + pyarrow Flight client).
- MISSING: `duckdb` CLI (use `.venv` python instead), `lighthouse` (use `npx lighthouse` / Playwright for UI CWV), `py-spy` (profile via cluster or cProfile in subagents).

## Footprint budget
- Local disk free: **39 GiB** → 50% ≈ **19.5 GiB** cap. This bounds TRANSIENT local Parquet generation space (datasets land in MinIO, not local disk).
- MinIO object-store capacity (192.168.1.5): TBD — probe via storage endpoints. Dataset sizing scaled to fit both; scale down, never skip.

## Query-suite architecture decision
- **Dual-engine comparison runs THROUGH the platform over the SAME Iceberg tables** (realistic path):
  - DuckDB engine = Python API `/query` path.
  - DataFusion engine = rust-flight Arrow Flight (pyarrow flight client from `.venv`).
- Local duckdb (`.venv`) is used ONLY for (a) generating TPC-H/synthetic Parquet, (b) an optional local-file control. The measured "DuckDB engine" number is the platform path.

## Branch/dirs
- Branch `perf/lake-cycle-0` off `main`. Clean slate: `main` has no `docs/perf/` and no `scripts/bench/` content (prior Foundry run lives on `demos/soak`/`perf/cycle-*`). Untracked working-tree files from demos/soak (docs/demos/, docs/perf/results/cycle-demo*) are NOT ours — never `git add` them.
