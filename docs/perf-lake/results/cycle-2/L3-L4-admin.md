# C2-L3 + C2-L4 — Admin-plane levers

**Deployed:** api + scheduler-worker `sha256:a62c863f` (commits dfb50f4 L3, e83aa68 L4) · **Date:** 2026-07-23

## L3 / CAT-117 — auth_enabled flag cache off-loop + enable-invalidation
**Problem.** The async dispatch called `cached_is_auth_enabled()` which, on a cache MISS, ran the synchronous `is_auth_enabled()` DB query **on the event loop** (C1 review LOW). Also, no explicit cache invalidation on flag toggle.

**Insight.** The flag cache only ever holds `True` (fail-safe), so **enabling auth is already immediate** (empty cache → miss → reads True → caches) and **disabling is intentionally TTL-delayed** (the safe direction). Invalidation is therefore already correct-by-design for the enable direction; the real defect was the on-loop miss read.

**Change.**
- `cached_is_auth_enabled_async()` — on miss, `await run_in_executor(is_auth_enabled)`; dispatch awaits it. Steady-state HIT still does zero I/O.
- `note_auth_enabled_changed(new_enabled)` — direction-aware: clears the cache only on **enable** (immediate); **disable** left to the TTL (fail-safe, never-disable-auth policy). Wired into the `PUT /flags/{key}` + `POST /flags/{key}/toggle` endpoints for `auth_enabled`.

**Verify (live @ a62c863f).** Auth enforced: invalid token → 401, no token → 401. Normal authed query works. 67 auth/middleware tests + 4 new (off-loop read, hit-no-IO, enable-invalidates, disable-preserves) green.

**AC:** ac-1 ✓ (miss read off-loop, unit-proven), ac-2 ✓ (enable invalidates within one request; disable fail-safe preserved), ac-3 ✓ (all auth tests green). **KEEP.**

## L4 / CAT-118 — Shield fails CLOSED on the query hot path (security)
**Problem (audit-confirmed).** `api/routes/query.py:267` + `:328` — on ANY Shield failure (HTTP error / unreachable / timeout) the query path returned `([], [])` → **no masking, no row filters** → silent unmasked/unfiltered **data leak** for every query. Gated by `data_policies`, which is **enabled: true live**. Blast radius: all authenticated `/query/*` + `/data/table` queries during any Shield outage/latency-spike/restart. (Table-level access *denials* still held — the leak was specifically masking/row-filtering.)

**Change.** New `_on_shield_failure()` shared by both call sites: **fail CLOSED by default** — raise `503` to block the query rather than leak. `SHIELD_FAIL_OPEN=true` (env, default false) is an explicit, logged opt-out for operators who prefer availability over masking guarantees. Genuine `PermissionError` still surfaces as 403 (unchanged).

**Why safe to ship unattended.** Fail-closed changes behavior **only when Shield actually fails** — steady-state (Shield healthy) is byte-identical, so there is **no availability cost in normal operation**; it only converts the currently-*leaking* failure window into a safe *block*. That is a strict security improvement, guardrail-aligned (policy correctness is sacred, §3/§8).

**Verify (live @ a62c863f).** Shield healthy → normal query `count(*) region = 5` succeeds (no regression). `is_shield_fail_open()` default = False (closed). Regression tests: default-closed (503), opt-in-open ([],[]), non-truthy→closed, table-path closed, permission-denied→403. 8 tests green.

**AC:** ac-1 ✓ (fail-open confirmed with file:line + blast radius, via subagent audit), ac-2 ✓ (contained fail-closed fix shipped + regression tests). **KEEP.** Follow-up (larger, not this cycle): cached last-known-good policy fallback so enforcement degrades to cached directives instead of hard-block — file for Cycle 3+.
