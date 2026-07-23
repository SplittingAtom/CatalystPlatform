# Demos & Soak — Run Ledger
Updated: <this commit> @ Cycle 0 DONE → Cycle 1 (Demo 1) NOT STARTED
Branch: `demos/soak` (off `feat/agent-runtime-headless` — the deployed event-driven platform)
Spec: WS `027664d7-cbfe-4a4d-a9ad-44555f89cc28` · System under test: `0caa3c5e`

## NEXT ACTION
Start **Demo 1 — Auto-Profiler**: build & check in a seeded single-file-ingestion generator on `demo.sensors_raw.*` + an armed Reaction (Auto-Profiler on `events:catalog`/`table.created`, subject_glob `demo.sensors_raw.*`) that spawns a headless agent to profile each new table. Arm budget + dead-man + a sane `max_concurrency` FIRST (don't defeat safety). Leave it running as a load generator. Read spec §4 Demo 1 only. Then ▸ checkpoint+clear.

## Frozen contract
`docs/demos/contract.md` v1.0.0 @ this commit — DO NOT change mid-test. Backend (6 endpoints, k6, `scripts/bench/config.sh`) + event-path (`scripts/bench/event-metrics.sh` → Prometheus/Valkey/AppDB) + dispatch-lag & gateway-429 (probe, per demo) + Console CWV (Playwright on /event-hub).

## Baseline
`docs/demos/baseline.md` @ this commit — idle. Raw: `docs/demos/results/baseline-idle/` (backend-summary.{txt,csv}, event-metrics.env).
**⚠ Flagged:** backend list path p95 elevated vs perf/cycle-3 (list_runtimes 6108, list_workspaces 3454, runtime_series 2694, api_health 713) — candidate Cycle-1 review (dispatcher/reconciler loops now in compute). Capacity endpoints fine (~160). Confirm with in-cluster attribution before blaming the event path.

## How to run the harness (reproduce)
- Event snapshot: `./scripts/bench/event-metrics.sh <label>` → `docs/demos/results/<label>/event-metrics.env` (Prometheus 192.168.1.80:30090 + ssh compute1).
- Backend: `cd scripts/bench && set -a; . ./.env; set +a; ./run-backend.sh <cycle>` (~3-4 min, >2min tool timeout → run in background). Copy summary.{txt,csv} into `docs/demos/results/<label>/`.

## Platform state (verify each on restart)
- compute 3/3; dispatcher = compute-startup daemon on all 3 (poll 1s). Check: `kubectl logs deploy/compute --since=30s | grep -i dispatch` (no errors=ok).
- 0 armed reactions (Auto-Profiler + Cascade-Steward from prior manual testing are DISARMED leftovers — NOT demo generators; the Demo-1 generator is new/seeded).
- Valkey DB **1**. events:all ~720 idle. Prometheus 192.168.1.80:30090 (LAN, reachable from laptop). App DB via `ssh compute1 → kubectl exec supabase-db-0 psql -U supabase -d supabase` (compute schema).
- Deploy: api image digest-pinned (api/compute/scheduler-worker/models); workspaces-app/-bff digest-pinned (`:latest` stale-caches — MUST pin digest).

## Running now (demo generators)
- (none — Cycle 0 baseline only)

## Cycle log
- Cycle 0 baseline: **DONE** @ this commit — event-metrics.sh harness, contract.md frozen, baseline.md (idle+backend).
- Demo 1 (Auto-Profiler, demo.sensors_raw.*): NOT STARTED ← NEXT
- Demo 2 (PII Sentinel, events:schema/column.added → masking): NOT STARTED
- Demo 3 (Pipeline→Auto-Profiler→Cost-Watchdog cascade, demo.orders_*): NOT STARTED
- Final soak report: NOT STARTED

## Delta table (vs frozen baseline; p95 ms)
| metric | baseline | demo1 | demo1+2 | demo1+2+3 |
|--------|----------|-------|---------|-----------|
| list_runtimes p95 | 6108 | | | |
| list_workspaces p95 | 3454 | | | |
| runtime_series p95 | 2694 | | | |
| capacity_native p95 | 170 | | | |
| api_health p95 | 713 | | | |
| node_cpu_busy% | 10.4 | | | |
| node_mem_used% | 23.0 | | | |
| drain_group_lag | 0 | | | |
| agents_in_flight | 0 | | | |
| dispatch_lag (probe) | n/a (no armed rx) | | | |

## Open tickets (Hadron WS, spec 027664d7)
- (none filed yet; the backend-p95 baseline observation is a candidate — file during Demo-1 review with attribution evidence, not before.)

## Key facts / gotchas
- Hadron WS: curl only (python urllib → "No route to host"). Ignite `GET $BASE/ignite?agent=demo-soak`.
- Ground truth: catalog `demo`; `system` reserved; single-file ingestion → `ingestion.completed`; headless agents refuse shared-lake mutation (own namespace only); agent-tier keys 429-rate-limited (handle backoff, don't defeat).
- Known residual perf-review risks (ticket if tripped): `/runtimes?all=true` tenant escape, identity collision, SSE tenant leak, no fleet quota, no compute alerting.
- Reaction/agent API not proxied by catalyst-api; via BFF `/bff/reactions/*` or `compute:8000` in-cluster. Spawn agent: `POST /runtimes` type=agent + agent_prompt.
