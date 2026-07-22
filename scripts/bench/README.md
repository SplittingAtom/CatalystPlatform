# Catalyst Foundry — Benchmark Harness & Frozen Contract

Reproducible performance harness for the Foundry platform. **The contract is
frozen after Cycle 0** — every optimization cycle re-runs this harness
*unchanged* so deltas are attributable. Re-measuring on a changed contract is
invalid; if a change is unavoidable, bump `CONTRACT_VERSION` in `config.sh` and
re-baseline (note it in the cycle report).

## One-command run

```bash
cp scripts/bench/.env.example scripts/bench/.env   # fill BENCH_EMAIL/PASSWORD
BENCH_STAMP="$(date -u +%FT%TZ)" scripts/bench/run-all.sh 0     # cycle 0 baseline
```

Results land in `docs/perf/results/cycle-<N>/`:
- `fixture.json` — git SHA, tool versions, cluster/fleet state at run time
- `backend/summary.txt` + `summary.csv` + per-endpoint `<name>.json` (raw k6)
- `provision/summary.csv` — POST→201 + DELETE→204 latency (only if `RUN_PROVISION=1`)
- `ui/` — Core Web Vitals per page (captured via web-perf tooling, see below)

## Tools (versions recorded in `fixture.json`)
- **k6** v2.1.0 — backend load generator (`k6-backend.js`)
- **curl/jq** — warm-up, token mint, fixture capture
- **Chrome DevTools (web-perf)** — UI Core Web Vitals
- **hey**, **ab** — available as cross-checks

## Frozen backend endpoint set (`config.sh` → `BACKEND_ENDPOINTS`)

| Name | Endpoint | Auth | VUs | Why |
|------|----------|------|-----|-----|
| `list_runtimes` | `GET /bff/runtimes` | yes | 20 | Runtime list — landing + project panel hot path (perf hotspot C1/list) |
| `list_workspaces` | `GET /bff/workspaces` | yes | 20 | Workspaces list |
| `capacity_native` | `GET /bff/capacity` | yes | 10 | Landing cluster tiles (compute `/capacity` proxy) |
| `capacity_named` | `GET /bff/metrics/query?query=cluster_capacity` | yes | 10 | Named-query metrics proxy, scope level (M5 fan-out) |
| `runtime_series` | `GET /bff/runtimes/{RID}/metrics/series?query=runtime_cpu&window=1h` | yes | 20 | Per-runtime metrics series (P4 seed request) |
| `api_health` | `GET /health` (API) | no | 20 | No-auth control / network floor |

- **Concurrency:** capacity endpoints run at 10 VUs (they fan out to Prometheus
  — 8 sequential scalar queries each; higher VUs would saturate Prom on the live
  single node). All others 20 VUs. Window 30 s. 12 warm-up requests precede each
  measured run (a cold `/bff/capacity` was measured at ~7 s vs ~0.4 s warm —
  cold-start artifacts are explicitly excluded).
- **Excluded:** `workspace_rollup` — live runtimes currently carry a **null
  `project_ref`**, so `_workspace_namespaces` returns 403 for every caller; it is
  not measurable against current live data. The named-query proxy is still
  covered by `capacity_named` (scope) + `runtime_series` (per-runtime).

## Provision micro-bench (mutating — opt-in)

`RUN_PROVISION=1 PROVISION_N=3 scripts/bench/run-all.sh <N>` provisions `N` dev
runtimes **sequentially** in `BENCH_PROJECT`, timing `POST→201` (the synchronous
~15-k8s-call create chain — the code-optimizable metric) and `DELETE→204`, with
a guaranteed teardown trap. Kept low-N + sequential to avoid destabilizing the
node (known DiskPressure-from-provision failure mode).

## UI Core Web Vitals

The four key pages (P1 landing tiles, P2 Workspaces→Projects, P3 Project page,
P4 Runtime detail) are measured with the Chrome DevTools web-perf tooling with
the `catalyst_token` cookie injected (the app reads it from `document.cookie`).
Captured: **LCP, INP, CLS, FCP, TBT** on desktop + mobile, cold + warm. Raw
traces and the summary table go to `docs/perf/results/cycle-<N>/ui/`.

## Target metric set (tracked baseline→final)
- **Backend:** per-endpoint `p50 / p95 / p99 / rps / err%`
- **Provision:** `POST→201 p50/p95`, `DELETE→204 p50/p95`
- **UI:** P1–P4 × {LCP, INP, CLS, FCP, TBT}
- **Operability:** scorecard High/Med/Low counts + reconciler k8s-calls-per-sweep

## Reproducibility rules
1. Baseline before change; no win credited unless it beats the recorded baseline
   on the identical harness.
2. Every run records git SHA + fixture + tool versions (`fixture.json`).
3. Numbers are copied from tool output, never estimated.
4. Secrets (`.env`) are gitignored; the token is minted at runtime, 0600, never
   printed or committed.
