# Workstream C — Admin & System-Configuration Re-measure (Cycle 1 Part 1)

**Cycle:** perf/lake-cycle-0 @ ce79e73 · **Date:** 2026-07-23 · **Mode:** live latency re-measure + baseline-scorecard delta
**Baseline:** results/cycle-0/review-admin.md (read-only scorecard, 3 P1-class + 9 lower items)

Cycle 1 Part 1 targeted the backend hot path (C0-F4). Two of the baseline scorecard's **top-5** admin improvements were directly delivered as a side effect, and both are now measured live.

---

## 1. Scorecard items resolved this cycle

| Baseline item | Status after C1 | Evidence |
|---|---|---|
| **P1** — Cache resolved `CurrentUser` per token/key + cache verified API keys (removes ~5 DB queries + bcrypt from every authenticated request) | **DONE** — T3/CAT-106 | `api/middleware/auth.py` auth-result cache (JWT users + verified keys keyed by sha256(secret)) + `is_auth_enabled` flag cache; security-reviewed SHIP; 1717 tests green. commit 3301597, digest d3a1a7c3. |
| **P3** — Make `/metrics` cheap + move the full catalog+S3 walk to a periodic background collector (the *top operational hazard*: public per-scrape catalog+MinIO walk) | **DONE** — C0-F4 fix / CAT-108 | `api/routes/metrics.py` + `core/catalog_metrics.py`: sweep moved off the event loop (`run_in_executor`), interval 10s→300s, legacy gauge loop gated. commits 9f50791 + f09c77c. |

P2 (Shield fail-open), P4 (config cache invalidation), P5 (k8s timeouts) remain **open** — candidates for later cycles (Shield/policy is a Part-2/engine-adjacent surface; config-cache + k8s are admin-plane cycle-2+ work).

---

## 2. Live latency measurements (@ ce79e73, warm pod)

### `/metrics` scrape cost — the headline admin win
Public endpoint; at baseline every scrape ran `collect_metrics()` + a full namespace/table re-list + per-table `get_table()` + `list(table.snapshots())` (S3 reads) synchronously on the event loop ⇒ **~15s per scrape**, freezing the whole pod on the Prometheus cadence (this *was* C0-F4).

| sample | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|---|
| time_total (s) | 0.132 | 0.040 | 0.030 | 0.023 | 0.024 | 0.020 | 0.022 | 0.024 |

**~15s → ~22ms typical (max 132ms) — −99.8%.** ~19/20 scrapes now serve cached gauges in ~30ms; the rare (5-min) sweep runs in a thread and no longer blocks the loop. The top operational hazard from the baseline scorecard is eliminated.

### Admin read endpoints (auth ON — guardrail §8: enforcement measured on)
| endpoint | http | latency (3 samples) | note |
|---|---|---|---|
| `/config/v2/status/sources` | 200 | 66 / 13 / 15 ms | config read path healthy, no regression |
| `/users?limit=50` | 403 | 32 / 21 / 23 ms | test user `claude@` is role `user` → correctly denied (authz enforced) |
| `/groups` | 403 | 21 / 18 / 18 ms | idem — permission denial, not a regression |
| `/catalog/health/status` | 404 | — | route path mismatch (not measured); n/a |

403s confirm authz is enforced on admin surfaces with the new auth cache in place — no bypass. Fast, sub-70ms responses on every admin read sampled; no latency regression from the T2/T3/T4 caches.

---

## 3. Verdict

Cycle 1 delivered **2 of the baseline's top-5 admin improvements** (P1 auth-cache, P3 /metrics cost) with the /metrics fix producing the single largest measured admin-surface win of the run so far (−99.8% scrape latency, and it doubles as the C0-F4 whole-pod-stall root-cause fix). No admin-surface regression observed. Remaining top items (Shield fail-open P2, config-cache P4, k8s timeouts P5) carried to later cycles.

**Follow-up filed/needed:** make the once-per-5-min ~15s /metrics catalog sweep a true background daemon (currently a rare in-request executor offload) — tracked as the CAT-108 follow-up.
