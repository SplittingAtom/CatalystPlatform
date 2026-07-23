# Demos & Soak — Run Ledger
Updated: (pending) @ Demo 2 built+deployed+spawning → verify agent + measure demo1+2 NEXT
Branch: `demos/soak` (off `feat/agent-runtime-headless` — the deployed event-driven platform)
Spec: WS `027664d7-cbfe-4a4d-a9ad-44555f89cc28` · System under test: `0caa3c5e`

## NEXT ACTION
**Demo 2 step 2 — verify agent correctness + measure demo1+2 delta.** The PII-Sentinel-D2 agent (running) should: detect the PII column, write a masking record to demo.pii_sentinel.masking_applied (its OWN namespace — check `SELECT * FROM demo.pii_sentinel.masking_applied`), attempt Shield /data-policies (expect 502 = gap c2685565), and NOT mutate demo.pii_raw. Verify 1:1 dedupe (one agent per column). Then capture demo1+2 delta (`event-metrics.sh demo1p2` + `run-backend.sh demo1p2`, ONE clean k6). Record docs/demos/demo2.md + delta table demo1+2 col. Then Demo-2 review → tickets (Shield gap c2685565 already filed) → keep-best: implement c2685565 (proxy mints Shield JWT from API-key principal) so the agent applies REAL policies → re-verify. Then Demo 3. BOTH generators stay running. (prior NEXT text below.)

<!-- prior: **Start Demo 2 — PII Sentinel.** (Demo 1 COMPLETE — generator+reaction still soaking; #1 leader-gate + #2 budget-cache + #3 group-leak all landed @ c248e12/c403dc5; remaining #4/#5/#6/#7 are backlog MED.) Build a checked-in generator (like deploy/demos/demo1/) that periodically produces a `demo.pii_raw.*` table with a PII-looking column, firing an `events:schema`/`column.added` (or equivalent schema) event, + an armed Reaction "PII-Sentinel-D2" whose headless agent APPLIES A MASKING POLICY on that column IN THE DEMO NAMESPACE (lake-acting, writes only its own namespace — not a shared-lake mutation). Arm guardrails (dedupe, max_concurrency, budget, dead_man) FIRST. A Demo-2 design brief (trigger event + masking API + generator curls + Shield caveats) is being produced by a subagent — incorporate it. Then verify success criteria (schema event fires; exactly one agent per event; agent applies the policy to its OWN table, refuses shared mutation), capture demo1+2 delta, review, tickets, keep-best. Demo 1 generator STAYS RUNNING (cumulative load). ▸ checkpoint+clear at each boundary.

### (DONE) Demo 1 — all steps + 3 improvements landed
- #1 leader-gate (f11d7171 @ c403dc5) — p95 elevation RESOLVED = single-laptop client artifact (compute ~40ms in-cluster). #2 budget TTL-cache (2d54b618 @ c248e12). #3 group-leak destroy-on-disarm/delete (417b46c6 @ c248e12, verified live arm→1/disarm→0). Correctness soak: N batches→N agents 1:1 dedupe, correct profiles, read-only, dead-man untripped. See docs/demos/demo1.md. Claim + implement **417b46c6** (consumer-group leak: call `destroy_consumer_group` for each matched stream in `services/compute/reactions.py` disarm+delete) and **d7fdbd83** (model-pin: thread a model override from `reaction.dispatch.runtime.model` → provisioner env → `agent-run.sh --model`, and set a cheap tier on Auto-Profiler-D1). Both S-effort; verify functionally (group gone after disarm; agent uses the pinned model) — no heavy re-measure needed (reliability/cost, not perf). One image build+deploy covers both. Then Demo 1 is complete → begin **Demo 2 (PII Sentinel)**: generator that adds a PII-looking column (fires `events:schema`/`column.added`) + a Reaction whose agent applies a MASKING policy in the demo namespace (lake-acting, writes only its own namespace). Read spec §4 Demo 2. Demo 1 generator STAYS RUNNING. ▸ checkpoint+clear between substantial tickets.

### (DONE this step) #1 leader-gate + p95 RESOLVED
Landed `perf(reactions): leader-gate the dispatcher` (SHA c403dc5, ticket f11d7171 COMPLETE, deployed img digest b28124). In-cluster attribution RESOLVED the Cycle-0 p95 flag: compute serves /runtimes in ~40ms in-cluster vs 6.1-6.8s laptop→BFF = single-laptop CLIENT/EDGE ARTIFACT, not backend. Kept as efficiency fix (3×→1× polling; api_health −251ms, runtime_series −893ms; list flat within client variance; dispatch stays exactly-once). See docs/demos/demo1.md §Step 4 + results/demo1-leadergate/.

---
### (prior) Demo 1 step 4 — implement #1 (keep-best): leader-gate the dispatcher [DONE, above] Claim WS ticket **f11d7171** (ready). ROOT CAUSE FOUND by review: `core/reactions/dispatcher.py` `_cycle` polls every 1s on ALL 3 compute replicas with NO leader election (the reconciler `core/compute/reconciler.py:392-428` uses `pg_try_advisory_lock`); it contends for the shared 12-conn app_db pool + threadpool with the `list_*` request handlers on the same pods → elevated list p95. Fix = mirror the reconciler's advisory-lock gate in the dispatcher `_loop` (pick a distinct lock key; only the leader replica runs `_cycle`; consumer groups still make it exactly-once but now only 1 replica polls). Then rebuild api image (digest-pin api+compute+scheduler-worker+models), redeploy compute, **re-measure backend list p95 (`run-backend.sh` — ONE clean k6, kill strays first) gated-vs-current**; keep if list p95 improves toward cycle-3 levels, revert if it regresses anything. Record to demo1.md + delta table. Then next tickets: #3 group-leak (S), #7 model-pin (S), #6/#5 (S). ▸ checkpoint+clear between substantial tickets. Demo 1 GENERATOR STAYS RUNNING.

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
- **Demo 1 generator** `CronJob demo1-sensors-generator` (`*/10`): creates `demo.sensors_raw.batch_<ts>` + ingests 50-row seed → ingestion.completed. **Reaction `Auto-Profiler-D1`** `89145caf-143e-45a5-9e74-d32a6105e4cc` ARMED. Correctness: N batches→N agents 1:1. SA key in secret `demo1-generator-key`.
- **Demo 2 generator** `CronJob demo2-pii-generator` (`*/10`): adds a PII column `ssn_<ts>` to `demo.pii_raw.customers` → **column.added on events:schema**. **Reaction `PII-Sentinel-D2`** id **6328d5ce-36c1-4ef3-922f-42ac81ff3c12** ARMED (dedupe {{subject.identifier}}, max_conc 2, budget 3M/180, dead_man). Agent detects PII → writes masking record to its OWN ns `demo.pii_sentinel.masking_applied` + attempts Shield `/data-policies`. SA `demo2-pii-sentinel` key in secret `demo2-generator-key` (has shield:contributor). Verified spawning end-to-end (column.added → agent). Deploy artifacts `deploy/demos/demo2/`.
- **Known gap surfaced (WS c2685565):** Shield/data-policies is JWT-only → X-API-Key agents get 502; agent records to own namespace but can't apply the real Shield policy. Demo-2 keep-best = mint a Shield JWT from the API-key principal in the proxy.
- Kick either: `sudo kubectl create job -n catalyst --from=cronjob/demo{1,2}-... demo{1,2}-manual-$(date +%s)`.

## Cycle log
- Cycle 0 baseline: **DONE** @ 01f6d06 — event-metrics.sh harness, contract.md frozen, baseline.md (idle+backend).
- Demo 1 (Auto-Profiler, demo.sensors_raw.*): **COMPLETE** — generator+reaction soaking; correctness PASS (N batches→N agents 1:1 dedupe, correct profiles, read-only); 3 improvements landed (leader-gate/budget-cache/group-leak); p95 elevation resolved=client artifact. docs/demos/demo1.md.
- Demo 2 (PII Sentinel, events:schema/column.added → masking): **steps 1 DONE (built+deployed+spawning), step 2 verifying** — agent applies masking to own ns demo.pii_sentinel + attempts Shield (gap WS c2685565). Artifacts deploy/demos/demo2/.
- Demo 3 (Pipeline→Auto-Profiler→Cost-Watchdog cascade, demo.orders_*): NOT STARTED
- Final soak report: NOT STARTED

## Delta table (vs frozen baseline; p95 ms)
| metric | baseline | demo1 | demo1+2 | demo1+2+3 |
|--------|----------|-------|---------|-----------|
| list_runtimes p95 | 6108 | 6113 | | |
| list_workspaces p95 | 3454 | 3298 | | |
| runtime_series p95 | 2694 | 2279 | | |
| capacity_native p95 | 170 | 207 | | |
| capacity_named p95 | 158 | 293 | | |
| api_health p95 | 713 | 716 | | |
| node_cpu_busy% | 10.4 | 11.0 | | |
| node_mem_used% | 23.0 | 24.1 | | |
| drain_group_lag | 0 | 0 | | |
| agents_in_flight | 0 | 1 | | |
| dispatch_lag (probe) | n/a | ~1.04s | | |

## Open tickets (Hadron WS, spec 027664d7) — Demo 1 review (ticket_type=feature; only `feature` is valid)
- ~~f11d7171 Dispatcher leader-gate~~ **DONE** @ c403dc5 (deployed; p95 elevation resolved = client artifact). Next: 417b46c6 (group-leak) + d7fdbd83 (model-pin) READY.
- ~~2d54b618 budget TTL-cache~~ DONE @ c248e12
- ~~417b46c6 group-leak destroy~~ DONE @ c248e12 (verified)
- ee5e9e2f Reliability: spawn failures retry forever (no DLQ) — MED — backlog
- de3fc11c Correctness: transient rate/concurrency skips drop event — MED (S) — backlog
- dc06637d Correctness: crash in dedupe→spawn window strands batch 24h — MED (S) — backlog
- d7fdbd83 Cost: pin cheap model tier for profiling reactions — MED (S) — backlog
- (Deferred/documented, not ticketed: #8 empty-batch spawn, #10 dispatch-lag Prom metric, #11 catalog-scoped SA key, #12 data.* injection surface — see docs/demos/demo1.md review table.)

## Key facts / gotchas
- Hadron WS: curl only (python urllib → "No route to host"). Ignite `GET $BASE/ignite?agent=demo-soak`.
- Ground truth: catalog `demo`; `system` reserved; single-file ingestion → `ingestion.completed`; headless agents refuse shared-lake mutation (own namespace only); agent-tier keys 429-rate-limited (handle backoff, don't defeat).
- Known residual perf-review risks (ticket if tripped): `/runtimes?all=true` tenant escape, identity collision, SSE tenant leak, no fleet quota, no compute alerting.
- Reaction/agent API not proxied by catalyst-api; via BFF `/bff/reactions/*` or `compute:8000` **only from inside a pod** (cluster DNS `compute:8000` is NOT resolvable from the compute1 HOST — use the BFF URL for host-run scripts; `apply.sh` uses `$REACTION_API` default BFF).
- Demo 1 SA key: Data-Engineer service account `demo1-sensors-generator`, key lives ONLY in k8s Secret `demo1-generator-key` (retrieve: `kubectl get secret demo1-generator-key -n catalyst -o jsonpath='{.data.API_KEY}' | base64 -d`). Not in git, not in a session temp file after a clear.
- Single-file ingest is 2 steps: `POST /tables` (create, fires table.created) then `POST /ingest/{ns:path}/{table}/json` multipart (append, fires ingestion.completed). append REQUIRES the table to pre-exist (500 otherwise). NDJSON (line-delimited), schema must match.
- Admin JWT expires ~1h — mint fresh each context: `POST $API/auth/login {email,password}` (admin@splittingatom.com/Catalyst123) → access_token. Bench user via `scripts/bench/mint-token.sh`.
- Leftover probe tables in demo.sensors_raw (batch_probe*, batch_sa*) from setup — harmless (ingested before the reaction armed → missed by "$" group). Drop at end-of-soak cleanup if desired.
