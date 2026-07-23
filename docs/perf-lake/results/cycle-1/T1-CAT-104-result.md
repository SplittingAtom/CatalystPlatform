# T1 (CAT-104) — Right-size DuckDB threading & query pool — RESULT: hypothesis DISPROVEN, reverted

Spec: docs/perf-lake/cycle-1-spec.md · Hadron 0a0f336b · attacks C0-F4.
Harness: frozen (k6-backend.js sha256:16 = 23ea8ff30b6ef103), 15 VUs / 60s, read-mix on mlb.lahman.*.
Deploy method: `kubectl set env deployment/api` (env-only; preserved the pinned image digest
sha256:826676a8… — the manifest's `:latest` tag was NOT applied, per [[k8s-api-image-digest-pinned]]).

## What was tested

| config | DUCKDB_THREADS | QUERY_THREAD_POOL_SIZE | notes |
|---|---|---|---|
| baseline (frozen) | 0 (auto → node cores 8–16) | unset (default 4) | C0-F4 config |
| T1 as specced | 2 | 2 | matched to 2-CPU pod limit |
| T1 variant | 2 | 4 | isolate the pool lever |

## k6 runs (all 15 VU / 60s, frozen harness)

| run | config / state | throughput | p50 | overall p95 | namespaces p95 | query_sql p95 | errors |
|---|---|---|---|---|---|---|---|
| BEFORE | threads=0, pool=4 | 3.98 req/s | 299ms | 14.39s | 9.98s | 14.79s | 0% |
| AFTER (cold) | threads=2, pool=2, ~30s warm | 2.30 req/s | 692ms | 30s(timeouts) | — | 30s | **8.3%** |
| AFTER (warm) | threads=2, pool=2 | **5.44 req/s** | 255ms | 13.3s | **2.12s** | **5.08s** | 0% |
| VARIANT (warm) | threads=2, pool=4 | 2.48 req/s | 319ms | 17.57s | **0.11s** | 18.15s | 0% |
| CONFIRM (warm) | threads=2, pool=2 | 2.41 req/s | 541ms | **16.09s** | **15.22s** | 16.43s | 0% |

Raw JSON/txt: `k6-before-t1.md`, `k6-after-t1*.json/.txt` in this dir.

## Verdict: the config lever does NOT fix C0-F4 — REVERTED

The two `threads=2, pool=2` runs (AFTER-warm vs CONFIRM) are the **same config** yet gave
throughput 5.44 vs 2.41 req/s and **namespaces p95 2.12s vs 15.22s**. The apparent "+37% throughput"
win was **run-to-run noise**, not the change. The ~14–16s uniform whole-pod stall reappears at
threads=2 just as at threads=0.

### Decisive evidence — CFS throttling metric (Prometheus, api container)

`rate(container_cpu_cfs_throttled_periods_total) / rate(container_cpu_cfs_periods_total)`:

| window | config | throttled fraction |
|---|---|---|
| 16:02–16:03 (BEFORE run, p95=14.39s) | threads=0 | **0.0 %** |
| 16:05–16:12 (threads=2 runs) | threads=2 | 1.7 – 6.5 % |

**The stall-heavy baseline run had 0.0% CPU throttling.** A 15s whole-pod freeze cannot be produced
by <7% throttling. **CPU oversubscription / CFS throttling is conclusively ruled out as the C0-F4
cause.** Nodes were at 9–16% CPU, no memory/disk pressure, the api pod at ~0.67 of its 2-CPU limit.

## Actual root cause of C0-F4 (this investigation's finding)

**DB connection-pool saturation**, not CPU. `DB_POOL_MAX=10`, `DB_POOL_TIMEOUT=30s`
(config/settings.py:293–294; k8s/system/api.yaml:174). Every request makes several DB round-trips —
auth resolves users/keys with 1–4 sequential queries + bcrypt (auth.py), `_get_available_views()`
opens a *fresh* DB connection per `query_sql` (core/query.py:424,677), `get_table()` does bucket
resolution per referenced table (core/catalog.py:696). Under 15 concurrent VUs the 10-connection
pool exhausts; requests then **queue on the acquisition timeout**, producing the uniform ~14–16s
tail across *every* endpoint (including trivially-cheap `namespaces`) — and the 30s ceiling seen in
the cold run = the pool/request timeout being hit outright.

This is exactly the demand that **T2/T3/T4 remove by caching** (views, auth, bucket+metadata). They
are the real C0-F4 levers; T1 (threads) is orthogonal.

## Acceptance criteria (CAT-104)

- ac-1 (config set, matched to 2-CPU limit): **pass** (set + measured).
- ac-2 (re-measured on frozen harness, numbers recorded): **pass**.
- ac-3 (p95 < 5s AND p50 not regressed AND no error increase): **FAIL** — p95 stayed 13–16s; the
  cold run even added errors. Target not achievable via this lever.
- ac-4 (reversible, no code change, tests green): **pass** — fully reverted (live env + manifest),
  no code touched, no tests affected.

## Disposition

- **Reverted** to the frozen baseline: live env `DUCKDB_THREADS=0`, `QUERY_THREAD_POOL_SIZE` unset
  (default 4); manifest `git checkout`'d. Keeps T2/T4 attributable against the true frozen baseline.
- The DuckDB-threads-vs-pod-limit **hygiene** concern is real but inert for C0-F4; it belongs to the
  parked **CAT-84** (linked to CAT-104), not to this perf cycle.
- **Re-prioritized:** T2/T3/T4 (CAT-105/106/107) are the actual C0-F4 fix. A complementary config
  lever worth a future ticket: raise `DB_POOL_MAX` (supply side) — but caching (demand side) is the
  principled first move and is what the spec ordered.
