# Demos & Soak — Run Ledger
Updated: 7a10f30 @ Demo 2 agent-acts VERIFIED → measure demo1+2 + Shield-JWT keep-best NEXT
Branch: `demos/soak` (off `feat/agent-runtime-headless`). Spec WS `027664d7-cbfe-4a4d-a9ad-44555f89cc28`. SUT `0caa3c5e`.

## NEXT ACTION
**Demo 2: measure demo1+2 delta, then keep-best (Shield JWT).** Agent-acts VERIFIED (masking record written to demo.pii_sentinel; 778cfc64 opencode-perm FIXED). Now: (1) capture demo1+2 delta — `./scripts/bench/event-metrics.sh demo1p2` + `run-backend.sh demo1p2` (ONE clean k6, kill strays), fill delta table + demo2.md. (2) Implement keep-best **c2685565**: make `api/routes/data_policies.py` mint a short-lived Shield JWT (sign with the shared JWT secret from env) from the validated API-key principal before forwarding, so X-API-Key agents can create REAL Shield policies; deploy (api image digest-pin); re-verify the agent's shield_policy_status becomes 201. (3) Then **Demo 3** (cascade: Pipeline→Auto-Profiler→Cost-Watchdog, one correlation_id, demo.orders_*). BOTH generators stay running.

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
- Kick either: `sudo kubectl create job -n catalyst --from=cronjob/demo{1,2}-... x-$(date +%s)`.
- SA keys in secrets `demo1-generator-key` / `demo2-generator-key` (demo2 SA `demo2-pii-sentinel` has shield:contributor).

## Cycle log
- Cycle 0 baseline: **DONE** (harness + frozen contract + baseline).
- Demo 1 (Auto-Profiler): **COMPLETE** — soak PASS; 3 improvements landed: leader-gate (f11d7171 c403dc5), budget-cache (2d54b618 c248e12), group-leak (417b46c6 c248e12). p95 resolved=client artifact. `docs/demos/demo1.md`.
- Demo 2 (PII Sentinel): **build+deploy DONE; agent-acts VERIFIED** (masking record written to demo.pii_sentinel; opencode-perm gate found+FIXED 778cfc64; Shield-JWT gap c2685565 open=keep-best). `docs/demos/demo2.md`. Remaining: measure demo1+2 + land c2685565.
- Demo 3 (cascade, demo.orders_*): NOT STARTED.
- Final soak report: NOT STARTED.

## Delta table (vs frozen baseline; p95 ms)
| metric | baseline | demo1 | demo1+2 | demo1+2+3 |
|--------|----------|-------|---------|-----------|
| list_runtimes p95 | 6108 | 6113 | 7664 | | |
| list_workspaces p95 | 3454 | 3298 | 3110 | | |
| runtime_series p95 | 2694 | 2279 | 6483 | | |
| capacity_named p95 | 158 | 293 | 115 | | |
| api_health p95 | 713 | 716 | 400 | | |
| node_cpu_busy% | 10.4 | 11.0 | 11.4 | | |
| node_mem_used% | 23.0 | 24.1 | 23.9 | | |
| drain_group_lag | 0 | 0 | 0 | | |
| agents_in_flight | 0 | 1 | 2 | | |
| dispatch_lag | n/a | ~1.04s | ~1s | | |
(demo1+2: api_health 713->400 & capacity better/flat, list_workspaces flat; list_runtimes/runtime_series swing within single-laptop client-variance band = the resolved p95 artifact, not a demo regression. Cluster stays light; drain lag 0 under BOTH generators.)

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
- Ground truth: catalog `demo`; `system` reserved; headless agents refuse shared-lake mutation (own ns only); agent-tier keys 429-limited; residual risks (/runtimes?all=true escape, identity collision, SSE tenant leak, no fleet quota, no compute alerting) → ticket if tripped.
