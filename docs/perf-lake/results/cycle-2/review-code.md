# Workstream D — Code Review of the Cycle-2 Part-1 Changed Surface

**Cycle:** perf/lake-cycle-0 · **Diff:** `a329cfd..HEAD` (L1–L4) · **Mode:** delegated subagent review + main-agent verification + fixes.
**Scope:** core/catalog_metrics.py, api/routes/metrics.py, api/main.py, api/middleware/auth.py, api/routes/config_v2.py, config/settings.py, api/routes/query.py, k8s/data/flight-rust.yaml.

## Verdict: SHIP. No Critical / High.

**Load-bearing claims verified correct:**
1. **Daemon lifecycle** — `start_` is idempotent (done-guard; single event loop → no race); each tick catches `Exception` (a bad tick never kills the loop) but re-raises `CancelledError`; `stop_` is safe if never started; first tick runs immediately then sleeps.
2. **`cached_is_auth_enabled_async`** — only `True` is ever cached; a MISS while disabled always re-reads; fail-safe preserved.
3. **`note_auth_enabled_changed`** — clears only on enable; disable is a no-op (fail-safe).
4. **Shield fail-closed holds everywhere** — all 7 `_check_*` call sites (query.py 541/702/778/879/910/968/1201) wrap the call in `try/except PermissionError` only, so the 503 `HTTPException` from `_on_shield_failure` propagates to FastAPI at every site. Table-level deny still raises 403. **No site swallows the fail-closed exception.**

**Clean per category:** Shield fail-closed default, immutability, config_v2 cache-notify wiring (flag_key-guarded, never breaks the write), `is_shield_fail_open` parsing, metrics-route stripping, flight-rust cpu bump.

## Findings + resolution

| Sev | Finding | Resolution |
|---|---|---|
| **Medium** | `catalog_metrics` daemon sweep (~15–30s) ran on the **shared default** ThreadPoolExecutor, so during a sweep other `run_in_executor(None)` work (auth-flag miss reads, storage-breakdown) could head-of-line-block. (Their "auth disabled → every request misses" framing is latent here — auth is enabled live, so misses are ~1/TTL — but the contention is real.) | **FIXED** (commit a674c12): daemon now uses a **dedicated single-thread executor**, so the long sweep never occupies the shared pool. Deliberately **did NOT** add negative-caching of `auth_enabled=False` (the reviewer's alt) — it would delay *enabling* auth, weakening the fail-safe. Deployed sha256:dc25fe7f. |
| Low | `stop_catalog_metrics_daemon` swallowed all shutdown errors silently. | **FIXED** — logs a genuine shutdown error; still swallows `CancelledError`. |
| Low | mid-file `import asyncio`; `Optional[asyncio.Task]` string annotation. | **FIXED** — `asyncio` moved to top imports; annotation tidied. |
| Low | Test gap: SQL-path `_check_data_policies_with_masking` fail-closed branch not unit-tested (needs a DB for table extraction); no test of the middleware awaiting the async variant. | Accepted — both `_check_*` route through the same `_on_shield_failure` (table path IS tested); daemon + auth-cache coverage judged "genuinely thorough". |

## Re-verify after fixes
18 daemon/collector tests green; deployed sha256:dc25fe7f: daemon-start log present, 10 scrapes 3–10 ms, gauges fresh (491 tables / 28 ns). No regression.
