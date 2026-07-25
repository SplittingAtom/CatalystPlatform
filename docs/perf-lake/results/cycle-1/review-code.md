# Workstream D — Code Review of the Changed Surface (Cycle 1 Part 1)

**Cycle:** perf/lake-cycle-0 @ ce79e73 · **Date:** 2026-07-23 · **Mode:** focused review of the C1 diff (`git diff e92f766..HEAD`)
**Reviewer:** delegated subagent (general-purpose) + verification by main agent.

Scope = only the files changed by T2/T3/T4 + the C0-F4 fix: `core/ttl_cache.py` (new), `api/middleware/auth.py`, `core/catalog.py`, `core/query.py`, `api/routes/metrics.py`, `core/catalog_metrics.py`, `api/routes/data.py`, `api/routes/views.py`, `core/iceberg_rest_adapter.py`, `config/settings.py`.

## Category verdicts (clean)

- **Cache correctness** — TTL math correct (`now >= expires_at`, `pop` on read); `max_entries` bounds memory (expired-first then oldest-insertion eviction); keys namespaced (`jwt:` / `apikey:` / `kind:sha256`) → no collisions.
- **Negative auth results** — never cached. Every auth branch caches only `if user is not None`; `validate_token_sync` runs before the cache on every request so expired/invalid JWTs are always re-rejected. `_auth_enabled_cache` is fail-safe (only `True` is cached; disabling is delayed by TTL — the safe direction, consistent with the never-disable-auth policy).
- **Concurrency** — `TTLCache`/`KeyedTTLCache` guard all store/value access with `threading.Lock`; loaders run outside the lock (bounded herd on expiry, documented). The metrics collector uses its own `Catalog` instance so its table cache doesn't race the route caches.
- **Immutability** — `CurrentUser` is now `frozen=True`; cached view/fusion dicts are read-only on the hot path.
- **Security / event-loop** — get_table cache keyed by `catalog.namespace.table` → deterministic single tier/bucket/creds, no cross-tenant credential leak; authz was never inside `get_table`, so no bypass. Secrets sha256-hashed before use as keys, never logged. The `/metrics` sweep is genuinely off-loop (`run_in_executor` + 300s rate-limit + early return) — no sync S3/DB left inline on an async handler in these diffs.

## Findings + resolutions

| Sev | Finding | Resolution |
|---|---|---|
| **HIGH** | `core/iceberg_rest_adapter.py:1163` — `commit_table` (a WRITE path) loaded its commit **base** table with `use_cache=True`, violating the stamped `get_table` contract ("MUST stay False for any caller that will write/commit — committing against a stale point-in-time table is unsafe"). Risk: within the 30s TTL a prior read populates the cache; an external engine's updateTable then commits against stale metadata → lost update / spurious `CommitFailedException`. Introduced by T4/CAT-107. | **FIXED** — `use_cache=False` + corrected comment. Added regression test `test_loads_base_table_without_read_cache`. *(Note: the post-commit response reload at :1208 may cache freely — `_cache_invalidate()` at :1203 clears `_table_cache`, so it reflects the committed state; verified `_cache_invalidate` clears the read cache at catalog.py:196, so no other write path needs extra invalidation.)* |
| **MEDIUM** | `api/routes/views.py` — only `create_view` invalidated the query-hot-path metadata cache; `update_view`/`delete_view` did not → a redefined or deleted view kept resolving to its old SQL for up to `QUERY_METADATA_CACHE_TTL` (30s). Introduced by T2/CAT-105. | **FIXED** — extracted `_invalidate_view_metadata_cache()` helper; called from create/update/delete. |
| LOW | `api/middleware/auth.py:404` — `cached_is_auth_enabled` still calls the sync `is_auth_enabled()` DB query on the event loop on a cache miss. Pre-existing (the cache only makes it rarer), not a regression. | Noted; candidate for the config-cache work in a later cycle. |

## Verdict

Ship. The auth/metadata/get_table caching work is sound, bounded, immutable, and free of auth-bypass or event-loop regressions. The one HIGH (commit base from cache) and one MEDIUM (view-cache invalidation asymmetry) were both fixed on this branch with a new regression test; **1727 unit tests green**. Deploy the fix (the current live image carries the HIGH).
