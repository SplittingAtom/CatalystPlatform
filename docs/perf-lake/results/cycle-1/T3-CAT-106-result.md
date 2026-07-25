# T3 (CAT-106) — Cache positive auth resolutions — RESULT: correct + security-reviewed + kept; within-noise; and it DISPROVES the DB-pool root-cause

Spec: docs/perf-lake/cycle-1-spec.md · Hadron 0a0f336b · attacks C0-F4.
Commits: d6ff03c (user/key cache) → 65cf84a (security-review fixes) → 3301597 (auth-enabled flag cache).
Deployed image digest sha256:d3a1a7c3… (api + scheduler-worker), GIT_SHA 3301597.
Harness: frozen (k6-backend.js sha256:16 = 23ea8ff30b6ef103), 15 VUs / 60s, mlb.lahman.*.

## Change
- `core/ttl_cache.py`: add `KeyedTTLCache` (bounded, thread-safe, per-key TTL; evicts oldest past
  `max_entries` — an unbounded token-keyed cache is a DoS vector). 9 unit tests.
- `api/middleware/auth.py`: cache POSITIVE resolutions only, keyed by `sha256(kind:secret)`:
  - JWT — `validate_token_sync` (signature+expiry) runs every request BEFORE the cache is consulted,
    so an expired/invalid token is never served from cache; only the user-resolution DB step is cached.
  - API keys — cache the verified `CurrentUser` so bcrypt+multi-query is skipped; revoked key stops
    within TTL.
  - `cached_is_auth_enabled()` — caches the per-request `is_auth_enabled()` DB flag check, FAIL-SAFE
    (only `enabled=True` cached → enabling is immediate, disabling is ≤TTL, the safe direction).
- Config: `AUTH_RESOLVED_CACHE_TTL` (default 30s; 0 disables), `AUTH_RESOLVED_CACHE_MAX` (10000).
- `models/auth.py`: `CurrentUser` frozen (shared cached instance must be immutable).
- Tests: **1717 unit pass** incl 20 new (KeyedTTLCache + security invariants).

## Security review (independent adversarial pass) — verdict SHIP at TTL=30
Confirmed-safe: expired/invalid JWT never served from cache; negatives never cached; no token/key
collision; bounded growth (only valid resolutions cached, hard cap + eviction); secrets hashed not
stored; no leak on auth-disabled/dev-bypass/module-no_auth paths; thread-safe under the executor.
Findings addressed: corrected the misleading "immediate invalidation" claim (invalidate is per-pod,
NOT wired to revoke — TTL is the sole bound; documented); froze `CurrentUser`. Bounded authz
staleness (role/permission/deactivation/revocation) == TTL — spec-accepted, kept short. Full verdict
folded into commit 65cf84a.

## k6 runs (15 VU / 60s, frozen harness)

| run | state | throughput | overall p95 | namespaces p95 | query_sql p95 | table/data_get p95 | errors |
|---|---|---|---|---|---|---|---|
| BEFORE-T3 r1 | on T2 image | 2.20 | 18.11s | 16.7s | 16.4s | 18.0/18.5s | 0% |
| BEFORE-T3 r2 | on T2 image | 3.17 | 15.63s | 15.4s | 15.9s | 15.8/15.7s | 0% |
| AFTER-T3 (user/key) A | warm | 3.46 | 15.43s | 15.44s | **1.94s** (lucky) | 15.4/15.7s | 0% |
| AFTER-T3 (user/key) B | warm | 3.40 | 15.54s | 13.35s | 15.44s | 16.0/15.7s | 0% |
| AFTER-T3+flag r1 | warm | 2.63 | 17.99s | 15.81s | 18.35s | 16.9/17.5s | 0% |
| AFTER-T3+flag r2 | warm | 4.06 | 15.33s | 12.05s | 15.27s | 15.7/15.2s | 0% |

Auth verified post-deploy: valid→200, invalid→401, none→401, query_sql→200. Cold-start note: a cold
auth cache makes the first post-rollout run a thundering herd (all VUs resolve auth from DB at once) →
health-probe timeouts → readiness flap; always warm + discard the first run.

## Verdict: KEEP T3; within-noise; DB-pool root-cause DISPROVEN

AFTER-T3 (with and without the flag cache) is **within the noise band** of BEFORE-T3 — p95 stays
~15–18s. Auth is now fully cached (user + key + the every-request enabled-flag) AND views/fusion are
cached (T2), yet the uniform ~15s tail persists on every endpoint.

### Decisive experiment — raise DB_POOL_MAX 10→30 (supply side)
On top of T2+T3, raised `DB_POOL_MAX` to 30 (env-only). Result: **no improvement** (p95 18.2s /
tput 1.75 warm; a 2nd run hit 30s timeouts + 7.7% errors). **If the ~15s stall were DB
connection-pool exhaustion, 3× the connections would have relieved it. It did not.** Reverted to 10.

**Conclusion: C0-F4 is NOT DB-connection-pool-bound.** Both prior hypotheses are now falsified:
- CPU oversubscription — falsified by the 0% CFS-throttling metric (T1).
- DB-pool saturation — falsified here (caching away DB queries didn't help; 3× pool didn't help).

The uniform ~15s ceiling that hits **even `/health`** (readiness flaps) indicates the whole
event-loop / sync-threadpool is periodically frozen — i.e. **event-loop-blocking synchronous work**
in the request path, dragging all concurrent requests (health included) down with it. Prime suspects
(evidence gathered): `list_namespaces` is a **sync** handler hitting pyiceberg; `get_table()` loads
Iceberg table metadata (pyiceberg `load_table` → **synchronous S3 `metadata.json` read** from MinIO)
per referenced table. A blocking S3/pyiceberg call on the hot path would produce exactly this
signature and is unaffected by DB caching or pool size.

## Acceptance criteria (CAT-106)
- ac-1 (short-TTL cache for JWT users + verified keys; config-driven): **pass** (unit-proven).
- ac-2 (authz correctness preserved; revoked key stops within TTL; regression tests): **pass**
  (20 tests + independent security review SHIP; negatives never cached; expired token never served).
- ac-3 (throughput up / p95 down vs post-T2): **NOT met** — within noise; C0-F4 is not DB-bound (see
  the DB_POOL_MAX experiment). Not achievable via auth caching.
- ac-4 (all auth/permission/Shield tests green; no weakening): **pass** (1717 unit green; enforcement
  verified live: invalid/none → 401).

## Disposition & next
- **KEEP T2+T3 deployed** (correct, security-reviewed, zero regression; they genuinely remove
  per-request DB work — good hygiene / defense-in-depth — even though C0-F4 is not DB-bound).
- **Reframe the C0-F4 root cause → event-loop-blocking synchronous work** (candidate: pyiceberg
  `get_table` S3 metadata reads + sync catalog handlers). **T4 (CAT-107, cache `get_table` metadata)
  is now the prime suspect-FIX** — not for DB-pool reasons, but because it removes the repeated
  synchronous S3 `metadata.json` reads that likely block the loop. It should be measured next, and
  the diagnosis confirmed by checking which handlers run blocking work in the event loop vs an executor.
