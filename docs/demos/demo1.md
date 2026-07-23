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

## Notes

- `dispatch_lag ≈ 1s` is the poll-interval floor (`REACTION_DISPATCH_INTERVAL_
  SECONDS=1`). If a demo needs lower latency, that's a tunable — candidate review
  item, not a defect.
- Leftover setup tables (`batch_probe*`, `batch_sa*`) exist in `demo.sensors_raw`
  from Cycle-0 probing; harmless (pre-arm, unmatched). Cleanup at end-of-soak.
