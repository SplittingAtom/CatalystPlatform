# Demos & Soak — Frozen Measurement Contract

**CONTRACT_VERSION: 1.0.0** · frozen at Cycle 0 · spec WS `027664d7`
**Do not change mid-test.** Re-measuring on a changed contract is invalid; if a
change is unavoidable, bump the version and re-baseline (note it in the cycle
report). Every number is copied from tool output, never estimated.

This contract extends the frozen **backend** contract in
[`scripts/bench/config.sh`](../../scripts/bench/config.sh) (`CONTRACT_VERSION
1.0.0`) with the **event-driven path**. Same live cluster, same hosts.

---

## A. Backend (reused, frozen)

Source: `scripts/bench/run-backend.sh <cycle>` → k6 against the 6 frozen
endpoints in `config.sh` (`list_runtimes`, `list_workspaces`, `capacity_native`,
`capacity_named`, `runtime_series`, `api_health`). Metrics per endpoint:
`p50 / p95 / p99 / rps / err%`. Params: `DURATION=30s`, `LIGHT_VUS=20`,
`HEAVY_VUS=10`, `PREWARM=12`. Output: `docs/perf/results/cycle-<cycle>/backend/`;
demos copies the summary to `docs/demos/results/<label>/backend-summary.{txt,csv}`.

> **Regression gate:** demo load must not push any endpoint's p95 materially past
> its baseline. A regression → review + revert-worst-lever.

## B. Event-driven path (new)

Source: `scripts/bench/event-metrics.sh <label>` → one instant snapshot from
Prometheus (`192.168.1.80:30090`) + Valkey + App DB (via compute1). Output:
`docs/demos/results/<label>/event-metrics.env`. Frozen params: `RATE_WIN=5m`,
`HIST_WIN=30m`. Convention: **`na` = no active series = idle-zero** (a counter/
gauge with no samples), never a fabricated value.

| Metric key | Meaning | Source |
|------------|---------|--------|
| `stream_lengths` | XLEN per Valkey stream | `catalyst_events_stream_length` |
| `events_published_per_s` | platform-wide event publish rate | `rate(catalyst_events_published_total[5m])` |
| `events_publish_errors` | cumulative publish failures | `catalyst_events_publish_errors_total` |
| `models_events_per_min` | gateway request events/min (RPM proxy) | `rate(catalyst_events_published_total{stream="events:models"}[5m])×60` |
| `agent_active_runs` | agents running now | `catalyst_agent_active_runs` |
| `agent_run_p95_s` | agent run-duration p95 | `histogram_quantile(.95, catalyst_agent_run_duration_seconds_bucket[30m])` |
| `spawn_provision_p95_s` | workspace/agent provisioning p95 | `catalyst_compute_workspace_provisioning_seconds_bucket` |
| `workspace_pods` | live workspace pods | `catalyst_compute_workspace_pods` |
| `compute_workspaces` | runtimes by status | `max by(status)(catalyst_compute_workspaces)` (dedups 3 replicas) |
| `quota_rejections` | fleet-cap rejections | `catalyst_compute_quota_rejections_total` |
| `sse_connections` | active SSE clients | `catalyst_sse_connections_active` |
| `node_cpu_busy_pct` / `node_mem_used_pct` | cluster load | `node_cpu_seconds_total` / `node_memory_*` |
| `drain_group_lag` | events:all → durable-log consumer lag | Valkey `XINFO GROUPS events:all` |
| `events_all_xlen` | firehose stream length | Valkey `XLEN events:all` |
| `reactions_by_status` | Reaction fleet | App DB `compute.reactions` |
| `agents_in_flight` | pending+running agents | App DB `compute.compute_workspaces` |
| `active_virtual_keys` | active gateway keys by tier | App DB `models.catalyst_virtual_keys` |

## C. Dispatch lag + gateway 429 (probe-measured, per demo)

Not in the idle snapshot (they require a live armed Reaction + traffic). Measured
during each demo from authoritative sources:

- **dispatch_lag** — time from the trigger event's Valkey `XADD` id (ms) to the
  spawned runtime's `compute.runtime.spawned` event / `agent_started_at`. Floor is
  the dispatcher poll interval (`REACTION_DISPATCH_INTERVAL_SECONDS=1s`). Reported
  as observed min/median/max over the demo window.
- **gateway_tokens / gateway_429** — from the per-Reaction usage rollup
  (`GET /reactions/{id}/usage` → `total_tokens`) and agent terminal states
  (a rate-limited run surfaces as `failed`/retry). 429s are **expected** under an
  agent-tier key — handled with backoff, never defeated.

## D. Console CWV (Event Hub)

Source: Playwright / web-perf tooling against `FOUNDRY_HOST/event-hub`, same
method as the existing UI CWV (P1–P4). Metrics: `LCP, INP, CLS, FCP, TBT`
(desktop + mobile, cold + warm). Dropped into
`docs/demos/results/<label>/console-cwv/`.

## E. Success-criteria checks (per demo, correctness — not perf)

Recorded in each `docs/demos/demoN.md`: the demo's ingestion fired
`ingestion.completed`, the Reaction spawned exactly the expected agents (dedupe
held), the agent wrote **only** its own namespace (shared-lake mutation refused),
and — Demo 3 — the cascade reconstructs from `catalyst.system.events` as one
`correlation_id` thread with **no loops** (dedupe bounds it).

---

## Frozen invariants

- Seeded data only; catalog `demo`; `system` reserved.
- Generators are **never torn down** — load is cumulative (1 → 1+2 → 1+2+3).
- Safety systems (dedupe, budgets, dead-man, rate limits, fleet cap) are **never
  disabled** to flatter a demo. Tripped safety / residual-risk items → Hadron
  ticket, not a silent workaround.
- Every reported number carries a **git SHA** + a path to raw output under
  `docs/demos/results/`.
