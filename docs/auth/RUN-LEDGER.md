# User Service Foundations — run ledger

Brief: [`PROMPT.md`](PROMPT.md) · Spec: `d45900dd-24f2-42e1-b617-9b97269b94e2`
(source of truth `docs/specs/user-service-foundations.md`) · Agent id: `usf-builder`

## Current phase

**Phase 2 — CAT-198 (E) in progress on `feat/user-service-foundations`.** CAT-197 completed (in_review) @ `555f184`. Phase 1 closed: gate GREEN @ `2932648`.

## Tickets

| Ticket | Stream | Status | Branch / worktree | Last commit |
|---|---|---|---|---|
| CAT-195 | B vocabulary + `authorize()` | in_review, merged `79338dc` | `usf/b-vocabulary` (worktree removed) | `0d280b8` |
| CAT-196 | C IdentityProvider | in_review, merged `2932648` | `usf/c-identity` (worktree removed) | `1ee0209` (rebased from `8d55c4a`) |
| CAT-197 | D introspection | in_review | `feat/user-service-foundations` | `555f184` (series `a6df554..555f184`) |
| CAT-198 | E identity events | in_progress (coordinator) | `feat/user-service-foundations` | — |

## Branches

| Branch | Base | Last commit |
|---|---|---|
| `feat/user-service-foundations` | `feat/catalyst-agents@c4775c8` | see git log |

## Gate status

| Gate | Status | Evidence |
|---|---|---|
| Baseline @ c4775c8 (+ CAT-199/200 fixes) | GREEN | unit 2844 passed · integration 163 passed / 4 skipped · conformance 33 passed · UI vitest 165 passed (9 files) |
| Phase 1 integration gate | **GREEN** @ `2932648` | unit 3160 · integration 168 / 6 skipped · conformance 33 · services/models 28 · services/workspaces 114 · UI vitest 175 (10 files) · `tsc --noEmit` clean · `test_access_level_admin_pg.py` 2/2 against embedded PostgreSQL 16.2 (pgserver, scratch venv; never the live DB) |
| CAT-197 complete | **GREEN** @ `555f184` | unit 3204 · integration 172 / 6 skipped · conformance 33 · services 28+114 · `cargo test` 88 · Opus security review (no CRITICAL; MEDIUM-HIGH lockout fixed). Not verified: live cluster / end-to-end Rust↔Python |
| CAT-198 complete | pending | — |

## How to run the suites

- Python: `POLARS_RTCOMPAT=1 .venv/bin/python -m pytest tests/unit -q` (also `tests/integration`, `tests/conformance`). System `python3` has no deps — use the repo `.venv`. No `pytest-xdist`, so no `-n`.
- UI: `cd ui && npx vitest run` (node environment; no jsdom / testing-library installed).

## Open issues filed by this run

| Ticket | What | State |
|---|---|---|
| CAT-199 | `_run()` helper in test_auth_cache/test_mcp_server used `asyncio.get_event_loop()` → 8 order-dependent unit failures | fixed `f1bae92`, in_review |
| CAT-200 | test_scheduler_ingestion_api.py payloads lacked now-required `write_mode` → 8 integration failures | fixed `3b69f0c`, in_review |
| CAT-201 | (B) who may grant the `admin` level — not exploitable now (no route checks `manage`), becomes HIGH once one does | open, not fixed |
| CAT-202 | (C) JWT validation accepts a mismatched `aud` (pre-existing; pinned by a test to flip on fix) | open, not fixed — introspection inherits it; contract must say so |
| CAT-203 | (C) identity sync links an unknown login to an existing user by email without email-confirmed check → possible account takeover (pre-existing) | open, not fixed — **flag to Chris** |
| CAT-204 | (D review) `_get_client_ip` trusts X-Forwarded-For from any peer → per-IP limits on login + introspection bypassable/abusable (pre-existing) | open, not fixed |
| CAT-205 | (D review) Rust executor skips Shield entirely when the caller has no identity (pre-existing; unreachable with auth on + introspection) | open, not fixed |

## Decisions taken unattended

1. **Baseline defects fixed before forking Phase 1** (CAT-199, CAT-200) so both worktrees start from a green suite and the gate is meaningful. Both are test-only changes; no production code and no assertions changed.
2. Hadron `GET /specs/{id}` needs the full UUID; the short `d45900dd` returns 400.
3. (B) `has_access()` and `authorize()` share one internal gate (`_holds_level`); `has_access` does NOT build `"m:write"` strings, which would change behaviour for custom-registered modules without a `write` action. Contributor = every non-`manage` declared action (justified alternative to `{read,write}`, in the ADR).
4. (B) Malformed permission strings deny even for super admin; client-supplied malformed/unknown permission → 400, valid-but-not-held → 403.
5. (B) New migration `docker/supabase/init/23-access-level-admin.sql` (+ `docker/supabase/migrations/add_access_level_admin.sql`): `access_level` enum gains `admin`. **Must be applied before the UI that offers `admin` is deployed**, or saving an admin grant 500s.
6. (C) `get_supabase_client` kept in `api/middleware/auth.py` as an alias bound to the neutral `get_identity_provider` because existing tests patch that name; `core/identity/compat.py` adapts legacy patched objects and fails closed. Guard test allow-lists exactly 4 provider-flavoured names. `core/supabase_client.py` is a re-export shim, still used by users.py, terminal.py, compute_ws.py, iceberg_oauth.py, flight_auth.py.
7. (C) Provider errors in the middleware now 401 (was 500) and no transport text is echoed.
8. (C) Out-of-ownership change: `config/settings.py` `AuthConfig.identity_provider` (`IDENTITY_PROVIDER`, default `supabase`). (B) out-of-ownership: `api/routes/modules.py`, `ui/src/types/auth.ts`, `docs/external-integration/catalyst-client.ts`.

9. (D) Introspection caller policy: self-introspection (the credential authenticates itself, in a header or as the body `token`); third-party (header ≠ body, `compare_digest`) needs `user_management:read`. Rust uses self-introspection, so there's no new service secret.
10. (D) `/auth/introspect` is a PUBLIC path in the middleware (the route authenticates itself → inactive = 200 `{"active":false}`). It validates regardless of the `auth_enabled` flag.
11. (D) No third cache: introspection resolves via the live `AuthMiddleware` instance (`get_credential_resolver()` registered in `__init__`). Python Flight calls it in-process. Revocation latency = 30 s server + consumer TTL (Rust 30 s) ≈ 60 s worst case.
12. (D) Rate limit: per-IP 600/min · 20000/h only. The failed-attempt lockout budget was removed after the security review (DoS lever, no guessing value). Rust forwards the client IP (HTTP: XFF first entry as IpAddr; gRPC: peer only).
13. (D) `exp` is JWT-only in v1. Rust Shield now uses the Catalyst principal id (matches Python /query; previously the GoTrue sub).
14. (D) **Deploy order:** api (with `/auth/introspect`) BEFORE flight-rust in introspection mode, else Flight denies everything. Rollback: `FLIGHT_AUTH_MODE=local_jwt`. `k8s/data/flight-rust.yaml` updated (not applied).

## Phase 2 recon (read-only, done while Phase 1 ran)

**CAT-197 / Rust "direct-DB path".** There is no DB path in `rust-flight`: `Cargo.toml` has no Postgres client. Today's path is:
(1) local HS256 JWT validation (`flight/auth.rs` `JwtValidator`, `SUPABASE_JWT_SECRET`, `FLIGHT_REQUIRE_AUTH`), used by both gRPC (`flight/server.rs`) and HTTP (`http/mod.rs` `validate_auth`);
(2) `groups/mod.rs` `GroupResolver`, which calls Python `GET /users/by-supabase-id/{id}/groups` with the caller's bearer and keeps a TTL cache (`GROUP_CACHE_TTL_SECONDS`), returning groups + `is_super_admin` for Shield.
Rust has **no API-key path**. "Direct-DB fallback" therefore means this local-JWT + group-resolver path, which stays behind the flag for one release.

**CAT-198 / AC-4 — security conflict.** Every domain publish is mirrored onto `events:all` (`core/event_hub.py:146`), but the Iceberg drain **excludes `events:auth` by default**. `config/settings.py:546` reads `EVENT_LOG_EXCLUDED_STREAMS`, default `"events:auth"`, with the comment: *"The query engine has no per-table ACL yet, so the Iceberg log is as visible as query-module access; auth events stay in the hot tier behind proper GBAC."* `query_event_log` (`mcp_server/server.py:~366`) takes a free WHERE clause with no per-user stream scoping. Lifting the exclusion would expose identity events (emails, who changed whose permissions) to every query-module user, which is a fail-open regression. Treat this as a spec/security conflict at CAT-198 time: issue ticket + evidence; don't just flip the default.
Also: `core/event_types.py:142` allowlists event types per stream (`events:auth` has only user.created/deleted/login/password_reset), so E must register its new types there.

## Merge log

| When | What | SHA |
|---|---|---|
| Phase 1 | `usf/b-vocabulary` (head `0d280b8`) merged `--no-ff` | `79338dc` |
| Phase 1 | `usf/c-identity` rebased onto `79338dc` (head `1ee0209`, force-pushed) and merged `--no-ff` | `2932648` |
