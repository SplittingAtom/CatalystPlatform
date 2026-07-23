# Demos & Soak — Run Ledger
Updated: b9dcb51 @ Demo 1 step 1 DONE (generator + armed reaction running) → step 2 (soak & measure) NEXT
Branch: `demos/soak` (off `feat/agent-runtime-headless` — the deployed event-driven platform)
Spec: WS `027664d7-cbfe-4a4d-a9ad-44555f89cc28` · System under test: `0caa3c5e`

## NEXT ACTION
**Demo 1 step 2 — soak & verify + measure delta.** Let the generator run a few `*/10` ticks. Verify success criteria: each tick fires `ingestion.completed`; Auto-Profiler-D1 spawns exactly ONE agent per new batch table (dedupe by subject holds — no dup spawns); the agent writes only its own namespace (refuses shared-lake mutation); agents complete before the next tick (concurrency ≤2). Then capture the **demo1** delta on the FROZEN contract: `./scripts/bench/event-metrics.sh demo1` + backend (`run-backend.sh demo1`, bg) + a dispatch-lag probe (event XADD id → compute.runtime.spawned). Record to `docs/demos/demo1.md`, fill the delta table demo1 column. Then ▸ checkpoint+clear → Demo 1 step 3 (6-dim review).

## Frozen contract
`docs/demos/contract.md` v1.0.0 @ 01f6d06 — DO NOT change mid-test. Backend (6 endpoints, k6, `scripts/bench/config.sh`) + event-path (`scripts/bench/event-metrics.sh` → Prometheus/Valkey/AppDB) + dispatch-lag & gateway-429 (probe, per demo) + Console CWV (Playwright on /event-hub).

## Baseline
`docs/demos/baseline.md` @ 01f6d06 — idle. Raw: `docs/demos/results/baseline-idle/` (backend-summary.{txt,csv}, event-metrics.env).
**⚠ Flagged:** backend list path p95 elevated vs perf/cycle-3 (list_runtimes 6108, list_workspaces 3454, runtime_series 2694, api_health 713) — candidate Cycle-1 review (dispatcher/reconciler loops now in compute). Capacity endpoints fine (~160). Confirm with in-cluster attribution before blaming the event path.

## How to run the harness (reproduce)
- Event snapshot: `./scripts/bench/event-metrics.sh <label>` → `docs/demos/results/<label>/event-metrics.env` (Prometheus 192.168.1.80:30090 + ssh compute1).
- Backend: `cd scripts/bench && set -a; . ./.env; set +a; ./run-backend.sh <cycle>` (~3-4 min, >2min tool timeout → run in background). Copy summary.{txt,csv} into `docs/demos/results/<label>/`.

## Platform state (verify each on restart)
- compute 3/3; dispatcher = compute-startup daemon on all 3 (poll 1s). Check: `kubectl logs deploy/compute --since=30s | grep -i dispatch` (no errors=ok).
- Armed reactions: **Auto-Profiler-D1** (the Demo 1 generator, see "Running now"). The old Auto-Profiler + Cascade-Steward from prior manual testing stay DISARMED leftovers (NOT demo generators).
- Valkey DB **1**. events:all ~720 idle. Prometheus 192.168.1.80:30090 (LAN, reachable from laptop). App DB via `ssh compute1 → kubectl exec supabase-db-0 psql -U supabase -d supabase` (compute schema).
- Deploy: api image digest-pinned (api/compute/scheduler-worker/models); workspaces-app/-bff digest-pinned (`:latest` stale-caches — MUST pin digest).

## Running now (demo generators) — verify each on restart
- **Demo 1 generator** `CronJob demo1-sensors-generator` (ns catalyst, `*/10`): creates `demo.sensors_raw.batch_<ts>` + ingests 50-row seed each tick. Check: `sudo kubectl get cronjob demo1-sensors-generator -n catalyst` (LAST SCHEDULE recent). Kick manually: `sudo kubectl create job -n catalyst --from=cronjob/demo1-sensors-generator demo1-manual-$(date +%s)`.
- **Reaction `Auto-Profiler-D1`** id **89145caf-143e-45a5-9e74-d32a6105e4cc** — ARMED. Guardrails: dedupe {{subject.identifier}}, max_concurrency 2, rate 6/min, budget 3M tok / 180 min, dead_man on. Check: `curl -s $FOUNDRY/bff/reactions -H "Authorization: Bearer $JWT" | grep Auto-Profiler-D1`. Trigger = events:ingestion/ingestion.completed, subject_glob demo.sensors_raw.*.
- Verified end-to-end @ this checkpoint: 1 manual tick → ingestion.completed → agent spawned (spawn_count=1).

## Cycle log
- Cycle 0 baseline: **DONE** @ 01f6d06 — event-metrics.sh harness, contract.md frozen, baseline.md (idle+backend).
- Demo 1 (Auto-Profiler, demo.sensors_raw.*): **step 1 (build & start) DONE** ← generator + armed reaction running. step 2 (soak & measure) = NEXT. Artifacts: `deploy/demos/demo1/` (cronjob.yaml, reaction.json, sensors-seed.ndjson, apply.sh, README).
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
- Reaction/agent API not proxied by catalyst-api; via BFF `/bff/reactions/*` or `compute:8000` **only from inside a pod** (cluster DNS `compute:8000` is NOT resolvable from the compute1 HOST — use the BFF URL for host-run scripts; `apply.sh` uses `$REACTION_API` default BFF).
- Demo 1 SA key: Data-Engineer service account `demo1-sensors-generator`, key lives ONLY in k8s Secret `demo1-generator-key` (retrieve: `kubectl get secret demo1-generator-key -n catalyst -o jsonpath='{.data.API_KEY}' | base64 -d`). Not in git, not in a session temp file after a clear.
- Single-file ingest is 2 steps: `POST /tables` (create, fires table.created) then `POST /ingest/{ns:path}/{table}/json` multipart (append, fires ingestion.completed). append REQUIRES the table to pre-exist (500 otherwise). NDJSON (line-delimited), schema must match.
- Admin JWT expires ~1h — mint fresh each context: `POST $API/auth/login {email,password}` (admin@splittingatom.com/Catalyst123) → access_token. Bench user via `scripts/bench/mint-token.sh`.
- Leftover probe tables in demo.sensors_raw (batch_probe*, batch_sa*) from setup — harmless (ingested before the reaction armed → missed by "$" group). Drop at end-of-soak cleanup if desired.
