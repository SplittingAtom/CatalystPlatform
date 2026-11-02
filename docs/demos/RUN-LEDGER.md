# Demos & Soak — Run Ledger
Updated: **✅ COMPLETE** — all 3 demos built+verified, full-soak delta captured, soak report written.
Branch: `demos/soak` (off `feat/agent-runtime-headless`). Spec WS `027664d7-cbfe-4a4d-a9ad-44555f89cc28`. SUT `0caa3c5e`.

## STATUS: COMPLETE ✅
Definition of done met: **3 end-to-end demos PASS** + full-soak measured under all 3 generators + `docs/demos/soak-report.md` written + real gaps ticketed (not hidden). All 3 generators remain live (never torn down).
- **Demo 1** Auto-Profiler — PASS (`docs/demos/demo1.md`). **Demo 2** PII Sentinel — PASS (`docs/demos/demo2.md`). **Demo 3** Event-Driven Cascade — PASS (`docs/demos/demo3.md`).
- **Demo 3 proof:** event-level cascade — one correlation `b4bb77f9`, exactly **3 `reaction.spawned` hops** (R1 4634f605 → R2 ff5d0b97 → R3 084042ed), each once, no loop; `data_equals` chaining proven live. Data-level handoff — post-fix, Stage B (8e46fd45) read Stage A's metric (5529.6) + decided "HIGH spend batch" = genuine work-product handoff.
- **Full soak (demo123):** 0% errors all 6 endpoints; p95s within band (runtime_series back to baseline); cluster 13% cpu / 28.5% mem; drain lag 0; 5 reactions armed; agents_in_flight 5; quota_rejections 0. No server-side regression.
- **Keep-best landed:** leader-gate (f11d7171) · budget-cache (2d54b618) · group-leak (417b46c6) · opencode-perm (778cfc64) · **data_equals matcher (e0652a5)** · cascade timeout 300→600 + audit table recorded_ts:timestamp.
- **Real gaps ticketed (flag-don't-hide):** **9034af05** (HIGH, NEW) JSON ingest infers types per-file → append 500 Mismatch in fields (silent data loss); **c2685565** (HIGH) Shield JWT-only blocks API-key agents. Backlog Demo-1 MED: ee5e9e2f, de3fc11c, dc06637d, d7fdbd83.

## NEXT ACTION
**None — effort COMPLETE.** Optional follow-ups (separate future work, if desired): implement ticket 9034af05 (ingest schema-coercion, TDD) and c2685565 (Shield JWT bridge). The 3 demo generators + 5 reactions stay armed as a living soak.

## Frozen contract
`docs/demos/contract.md` v1.0.0 — DO NOT change. Backend (6-endpoint k6, `scripts/bench/config.sh`) + event path (`scripts/bench/event-metrics.sh` → Prometheus/Valkey/AppDB) + dispatch-lag/gateway-429 probes + Console CWV.

## Baseline
`docs/demos/baseline.md` — idle (`results/baseline-idle/`). The "list p95 elevation" flag is **RESOLVED = single-laptop client/edge artifact** (compute serves /runtimes ~40ms in-cluster vs 6.1-6.8s laptop→BFF). Backend is healthy; for true backend p95 use in-cluster k6.

## How to run harness
- Event snapshot: `./scripts/bench/event-metrics.sh <label>` (Prometheus 192.168.1.80:30090 + ssh compute1).
- Backend: `cd scripts/bench && set -a; . ./.env; set +a; ./run-backend.sh <label>` (~3-4min; >2min tool timeout → run bg; **ONE k6 at a time**, kill strays: `pkill -f k6`). Copy summary.{txt,csv} → `docs/demos/results/<label>/`.

## Running now (demo generators — verify on restart; NEVER torn down)
- **Demo 1** `CronJob demo1-sensors-generator` (`*/10`) → `demo.sensors_raw.batch_<ts>` + ingest → `ingestion.completed`. **Reaction `Auto-Profiler-D1`** `89145caf-143e-45a5-9e74-d32a6105e4cc` ARMED (dedupe subject, conc 2, budget 3M/180, dead_man). Agent read-profiles the batch. Correctness held: N batches→N agents 1:1.
- **Demo 2** `CronJob demo2-pii-generator` (`*/10`) → adds PII col `ssn_<ts>` to `demo.pii_raw.customers` → `column.added` on **events:schema**. **Reaction `PII-Sentinel-D2`** `6328d5ce-36c1-4ef3-922f-42ac81ff3c12` ARMED (same guardrails). Agent detects PII → writes masking record to OWN ns `demo.pii_sentinel.masking_applied` + attempts Shield `/data-policies`.
- **Demo 3** `CronJob demo3-orders-generator` (`*/10`) → `demo.orders_raw.batch_<ts>` + ingest 40 orders → `ingestion.completed`. **3-hop cascade** (all ARMED, timeout 600): R1 `Cascade-Stage-A-Profiler-D3` `4634f605` (match batch_*) → R2 `Cascade-Stage-B-CostWatchdog-D3` `ff5d0b97` (data_equals reaction_id=R1) → R3 `Cascade-Stage-C-Steward-D3` `084042ed` (data_equals reaction_id=R2). Each agent reads prior stage's row from `demo.orders_insights.cascade_audit` + writes its own → completion-driven handoff under ONE correlation. Re-deploy: `deploy/demos/demo3/apply.sh` (threads ids, arms downstream-first). SA key = demo2's (`/tmp/demo2-sk.txt`).
- Kick any: `sudo kubectl create job -n catalyst --from=cronjob/demo{1,2,3}-... x-$(date +%s)`.
- SA keys in secrets `demo1-generator-key` / `demo2-generator-key` / `demo3-generator-key` (demo2 SA `demo2-pii-sentinel` has shield:contributor; demo3 reuses it).

## Cycle log
- Cycle 0 baseline: **DONE** (harness + frozen contract + baseline).
- Demo 1 (Auto-Profiler): **COMPLETE** — soak PASS; 3 improvements landed: leader-gate (f11d7171 c403dc5), budget-cache (2d54b618 c248e12), group-leak (417b46c6 c248e12). p95 resolved=client artifact. `docs/demos/demo1.md`.
- Demo 2 (PII Sentinel): **DONE** (build+deploy+agent-acts VERIFIED; opencode-perm keep-best landed 778cfc64; Shield-JWT c2685565 deferred to backlog; demo1+2 delta measured, no regression). Both generators soaking. `docs/demos/demo2.md`. Old line: (masking record written to demo.pii_sentinel; opencode-perm gate found+FIXED 778cfc64; Shield-JWT gap c2685565 open=keep-best). `docs/demos/demo2.md`. Remaining: measure demo1+2 + land c2685565.
- Demo 3 (Event-Driven Cascade, demo.orders_*): **COMPLETE/PASS** — event cascade (3 hops, 1 correlation `b4bb77f9`, no loop; `data_equals` matcher e0652a5 proven live) + data-level handoff confirmed post-fix (8e46fd45 B read A's product & decided). Surfaced+ticketed ingest bug 9034af05; keep-best landed (timestamp col + timeout 600). `docs/demos/demo3.md`.
- Final soak report: **DONE** — `docs/demos/soak-report.md` (3 demos, full-soak delta, tickets, verdict).

## Delta table (vs frozen baseline; p95 ms)
| metric | baseline | demo1 | demo1+2 | demo1+2+3 |
|--------|----------|-------|---------|-----------|
| list_runtimes p95 | 6108 | 6113 | 7664 | 6644 |
| list_workspaces p95 | 3454 | 3298 | 3110 | 3170 |
| runtime_series p95 | 2694 | 2279 | 6483 | 2152 |
| capacity_named p95 | 158 | 293 | 115 | 193 |
| api_health p95 | 713 | 716 | 400 | 498 |
| errors (all) | 0% | 0% | 0% | 0% |
| node_cpu_busy% | 10.4 | 11.0 | 11.4 | 13.0 |
| node_mem_used% | 23.0 | 24.1 | 23.9 | 28.5 |
| drain_group_lag | 0 | 0 | 0 | 0 |
| agents_in_flight | 0 | 1 | 2 | 5 |
| dispatch_lag | n/a | ~1.04s | ~1s | ~1s |
(FULL SOAK demo1+2+3: 0% errors all endpoints; every p95 within band, runtime_series back to baseline (2152), api_health low (498); list_runtimes 6644 = resolved single-laptop client artifact. Cluster 13% cpu / 28.5% mem, drain lag 0 under ALL 3 generators + 5-agent fleet. No server-side regression. → docs/demos/soak-report.md.)

## Open tickets (Hadron WS 027664d7; ticket_type=`feature` ONLY valid)
- DONE: f11d7171 leader-gate · 2d54b618 budget-cache · 417b46c6 group-leak.
- **c2685565** Shield/data-policies JWT-only → X-API-Key agents can't create policies — HIGH — **Demo-2 keep-best** (mint Shield JWT from API-key principal in the proxy).
- **778cfc64** headless opencode tool-permission gate blocks acting agents — HIGH — **FIX LANDED** (opencode.json permission:allow, image rebuilt digest 1e71eb); verify + complete.
- Backlog (Demo 1 MED): ee5e9e2f spawn-DLQ · de3fc11c transient-skip-drop · dc06637d dedupe-crash-window · d7fdbd83 model-pin.

## Key facts / gotchas
- Hadron: **curl only**; ticket lifecycle backlog→ready→claim→complete (can't complete a backlog ticket). Project `/notes` 404 → use `/memories`. `ticket_type` must be `feature`.
- Reaction/agent API NOT on catalyst-api; use BFF `/bff/reactions/*` (host) or `compute:8000` (in-pod only — cluster DNS unreachable from compute1 host).
- Deploy: api image (localhost:30500) shared by api/compute/scheduler-worker/models — **digest-pin** (`:latest` stale-caches). Runtime image `workspace-opencode:latest` → Forgejo `catalyst-containers`; agent Jobs pull Always (fresh each spawn). opencode config is **strict JSON** (no comment keys).
- Ingest = 2 steps (POST /tables create, then POST /ingest/{ns:path}/{table}/json multipart NDJSON append; table must pre-exist). Add column = POST /tables/{ns:path}/{table}/schema/columns → `column.added` on events:schema (subject=`cat.ns.table.col`; data has no column_name → parse from subject).
- Masking = POST /data-policies (Shield proxy; policy_type masking + masking_columns/function). Shield JWT-only (see c2685565).
- Admin JWT ~1h: `POST $API/auth/login {admin@splittingatom.com/Catalyst123}`. Prometheus 192.168.1.80:30090. Valkey DB **1**. App DB via `ssh compute1 → kubectl exec supabase-db-0 psql -U supabase -d supabase` (compute schema).
- **Cascade chaining (Demo 3):** `ReactionMatch.data_equals` (matcher e0652a5, shipped in api image, live on compute) gates on `event.data[key]==value`. Every `agent.result` carries `data.reaction_id`=spawning reaction + source `correlation_id`, so `data_equals={reaction_id:<prev>}` = deterministic completion-driven chain, immune to other demos' shared-stream results, terminates (final result matches nobody). Event cascade advances on agent completion-OR-timeout (robust to slow models); data-level handoff needs generous `timeout_seconds` (600 for open models).
- Ground truth: catalog `demo`; `system` reserved; headless agents refuse shared-lake mutation (own ns only); agent-tier keys 429-limited; residual risks (/runtimes?all=true escape, identity collision, SSE tenant leak, no fleet quota, no compute alerting) → ticket if tripped.

## 2026-10-31 — decommissioned

All three demos removed from the cluster (CronJobs, Secrets, ConfigMaps, 7
Reactions, 2 service accounts, the whole `demo` catalog = 2,097 tables, ~27 GB
S3). Reason: the per-batch table pattern had grown the catalog to 2,333 tables
and the metrics sweep was re-reading all of them every 5 minutes. Manifests in
`deploy/demos/` are reference-only now — see its README.
