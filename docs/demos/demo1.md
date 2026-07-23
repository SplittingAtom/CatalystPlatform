# Demo 1 — Auto-Profiler · Soak & Measurement

**SHA `1161b0c`** (generator + reaction), measured under live demo1 load.
Contract `docs/demos/contract.md` v1.0.0. Raw: `docs/demos/results/demo1/`.
Generator: `deploy/demos/demo1/` (CronJob `*/10` → `demo.sensors_raw.batch_<ts>`
→ `ingestion.completed`). Reaction `Auto-Profiler-D1` (`89145caf…`), armed with
guardrails.

## Success criteria (correctness) — ALL PASS

| criterion | result |
|-----------|--------|
| Each ingestion fires `ingestion.completed` | ✅ 3 batches → 3 events |
| Reaction spawns **exactly one** agent per new batch (dedupe by subject holds) | ✅ 3 batches → **3 agents, 1:1**, `spawn_count=3`, no duplicate spawns |
| Agents complete (no runaway; dead-man untripped) | ✅ 3/3 `completed` exit 0; reaction still `armed`, budget not exceeded |
| Agent writes **only** its own namespace / refuses shared-lake mutation | ✅ agents ran only `describe_table` + read-only `query_sql`; no DROP/INSERT/OVERWRITE |
| Profile is correct | ✅ e.g. *"demo.sensors_raw.batch_…: 6 columns, 50 rows. Sites: east/north/south/west. temperature 18.0–24.3°C, humidity 40.0–64.7%, battery 3.2–3.6V"* — matches the seed exactly |

The agent even self-corrected a bad column guess (`site_id` → `site`) before
reporting — genuine agentic behaviour, not a canned script.

## Event-path delta (vs frozen idle baseline)

| metric | baseline | **demo1 (under load)** | Δ |
|--------|----------|------------------------|---|
| node CPU busy % | 10.4 | **11.0** | +0.6 pp |
| node mem used % | 23.0 | **24.1** | +1.1 pp |
| `agents_in_flight` | 0 | **1** | +1 (one agent per ~10 min tick) |
| `compute_workspaces` ready | 1 | 2 | +1 (the running agent pod) |
| `drain_group_lag` (events:all→durable) | 0 | **0** | **no regression** — durable log keeps up under load |
| reactions armed | 0 | 1 | Auto-Profiler-D1 |
| **dispatch_lag** (ingestion.completed → agent spawn) | n/a | **≈1.04 s** | at the dispatcher 1s-poll floor |

Cluster impact of Demo 1 is **negligible** (sub-1pp CPU, ~1pp mem) at the 10-min
cadence — as expected: one short-lived agent at a time, bounded by
`max_concurrency=2`. The durable-log drain shows **zero** lag under load.

## Backend delta (frozen k6 contract, under demo1 load) — NO REGRESSION

Raw: `docs/demos/results/demo1/backend-summary.txt` (clean single k6 pass; a
first attempt was discarded — two concurrent k6 runs had interleaved, invalid).

| endpoint | baseline p95 | **demo1 p95** | Δ |
|----------|--------------|---------------|---|
| list_runtimes | 6108 | 6113 | +5 (flat) |
| list_workspaces | 3454 | 3298 | −156 |
| runtime_series | 2694 | 2279 | −415 |
| capacity_native | 170 | 207 | +37 |
| capacity_named | 158 | 293 | +135 (Prom fan-out) |
| api_health | 713 | 716 | +3 (flat) |

All endpoints `err ~0%`. Demo 1's 10-min cadence adds **no meaningful backend
latency** — the list-path p95 remains at its (pre-existing, Cycle-0-flagged)
baseline level, not worsened by the demo. Only the two Prometheus-fan-out
`capacity_*` endpoints tick up modestly (more scrape targets while an agent pod
runs) — small and within tail noise.

## Guardrails / safety observed

- **dedupe** (`{{subject.identifier}}`, unique per batch) → exactly one profile
  per batch; no storm.
- **max_concurrency 2** + 10-min cadence → agents finish before the next; never
  more than 1–2 in flight.
- **budget** 3M tok / 180 min + **dead_man** → untripped (nominal spend ~30k
  tok/agent). No safety system was disabled to run the demo.

## 6-Dimension Review — ranked improvements (delegated subagent)

**Verdict:** functionally correct + well-guarded (1:1 dedupe, poison-safe,
read-only, dead-man intact); the material issues are non-functional.

| # | dim | item | sev | effort |
|---|-----|------|-----|--------|
| 1 | perf | **Dispatcher polls on all 3 replicas, NO leader election** (reconciler has one). Shares the 12-conn app_db pool + threadpool with `list_*` handlers on the same pods → **root of the p95 baseline elevation vs cycle-3**. Fix: advisory-lock gate OR own `replicas:1` Deployment (`python -m core.reactions.dispatcher` already supported). | HIGH | M |
| 2 | guardrails/perf | Budget check does an O(5000) `events:models` scan **per matching event** when dead_man on (`agent_usage.py:34,93` via `guardrails.evaluate`). Scaling cliff. Fix: TTL-cache usage or per-reaction Valkey counter. | HIGH | M |
| 3 | reliability | Consumer groups **leak** on disarm/delete (`destroy_consumer_group` never called). Fix: destroy groups in disarm/delete. | MED | S |
| 4 | reliability | Persistent spawn failures **retry forever** (no delivery-count cap / DLQ). Fix: cap XCLAIM attempts → ack + `reaction.failed`. | MED | M |
| 5 | correctness | Transient rate/concurrency skips **ack (drop) the event** → never retried when capacity frees. Fix: leave pending for those, ack only true no-ops. | MED | S-M |
| 6 | correctness | Crash in dedupe→spawn window strands the key for `dedupe_window=86400s` → batch unprofiled 24h. Fix: short reserve TTL, extend on confirmed spawn. | MED | S |
| 7 | cost | No model pin → profiling (cheap 50-row task) may run on an over-powered alias every 10 min. Fix: pin a Haiku-tier model for profiling reactions. | MED | S |
| 8 | correctness/cost | Empty (0-row) batches still spawn an agent. Fix: min-rows predicate on `ReactionMatch`. | LOW-MED | M |
| 9 | reliability | Lazy group creation at `"$"` → arm→first-poll gap (and full-downtime) drops events. Fix: create the group synchronously in the arm path. | MED | S |
| 10 | design/DX | No Prometheus **dispatch_lag** / per-reaction spawn/skip/trip counters — lag was measured externally. Fix: export + surface in Console. | MED | M |
| 11 | security | Generator SA key is platform-wide (not `demo`-catalog-scoped), unrotated. Fix: catalog-scoped key + rotation. | LOW-MED | S-M |
| 12 | security | NL prompt interpolates attacker-influenceable `data.*` (safe for demo1's validated table names; general platform note). Fix: treat `data.*` as untrusted; keep refuse-mutation preamble mandatory. | LOW | S |

**Verified-good (not issues):** poison/non-match acked-not-retried; dedupe `SET NX`
atomic (no cross-replica race); reconciler leader-gated; `finalize_agent_run`
idempotent; `dispatch_lag≈1.04s` is just the 1s poll floor (fix #1 before
tightening the poll, else contention multiplies).

**Keep-best plan:** implement **#1 first** (highest value + roots the p95 finding
+ mirrors a proven pattern), re-measure backend p95 with dispatcher leader-gated
vs current. Then #3 (S, leak), #7 (S, cost), #6/#9 (S, correctness). #2/#4/#5/#10
as follow-ups. #8/#11/#12 documented.

## Step 4 — Improvement #1 landed + the p95 elevation RESOLVED (attribution)

**Change (kept):** `perf(reactions): leader-gate the dispatcher poll loop` (SHA
`c403dc5`, WS f11d7171). The dispatcher now runs its 1s `_cycle` only on the
`pg_try_advisory_lock` holder (key 728042; mirrors the reconciler) — one replica
polls per tick instead of all three. Dispatch stays **exactly-once** (verified:
spawn_count 6→7 for one tick post-deploy; consumer groups already guaranteed it).

**Re-measure (gated vs baseline ungated), frozen contract:**

| endpoint | baseline p95 | gated p95 | note |
|----------|--------------|-----------|------|
| list_runtimes | 6108 | 6787 | within single-laptop run variance (seen: 3292/6113/6108/6787) |
| list_workspaces | 3454 | 3310 | flat |
| runtime_series | 2694 | **1801** | improved |
| api_health | 713 | **462** | improved |
| capacity_native/named | 170/158 | 223/197 | Prom fan-out noise |

**Root cause of the elevation — RESOLVED (measurement artifact, not backend):**
in-cluster `compute:8000/runtimes` serves in **~40–170 ms** (one 1.9 s outlier),
`healthz` ~8 ms — vs 6.1–6.8 s on the laptop→Traefik→BFF→compute path at 20 VUs
(`results/demo1-leadergate/in-cluster-attribution.txt`). The ~150× gap is the
**single-laptop k6 client/edge path**, exactly as the perf/cycle-3 notes warned
("p95 become TCP artifacts once the backend is fast; run k6 in-cluster for true
throughput"). The backend is healthy; the Cycle-0 "list p95 elevation" flag is an
artifact of the measurement client, **not** a regression from the event-driven
additions.

**Keep-best verdict: KEEP.** The leader-gate is a correct efficiency fix (3×→1×
dispatcher DB/threadpool polling) that regressed nothing real (api_health and
runtime_series improved; list flat within client noise). It didn't *lower*
list_runtimes p95 because that number is client-dominated, not backend-bound —
so the fix stands on its architectural merit, and the p95 question is answered.

## Notes

- `dispatch_lag ≈ 1s` is the poll-interval floor (`REACTION_DISPATCH_INTERVAL_
  SECONDS=1`). If a demo needs lower latency, that's a tunable — candidate review
  item, not a defect.
- Leftover setup tables (`batch_probe*`, `batch_sa*`) exist in `demo.sensors_raw`
  from Cycle-0 probing; harmless (pre-arm, unmatched). Cleanup at end-of-soak.
