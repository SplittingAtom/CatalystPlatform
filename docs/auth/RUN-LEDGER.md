# User Service Foundations — run ledger

Brief: [`PROMPT.md`](PROMPT.md) · Spec: `d45900dd-24f2-42e1-b617-9b97269b94e2`
(source of truth `docs/specs/user-service-foundations.md`) · Agent id: `usf-builder`

## Current phase

**Phase 1 — B ║ C running in parallel worktrees.**

## Tickets

| Ticket | Stream | Status | Branch / worktree | Last commit |
|---|---|---|---|---|
| CAT-195 | B vocabulary + `authorize()` | in flight (subagent) | `usf/b-vocabulary` @ `../CatalystPlatform-usf-b` | — |
| CAT-196 | C IdentityProvider | in flight (subagent) | `usf/c-identity` @ `../CatalystPlatform-usf-c` | — |
| CAT-197 | D introspection | backlog (gated on Phase 1) | `feat/user-service-foundations` | — |
| CAT-198 | E identity events | backlog (gated on CAT-197) | `feat/user-service-foundations` | — |

## Branches

| Branch | Base | Last commit |
|---|---|---|
| `feat/user-service-foundations` | `feat/catalyst-agents@c4775c8` | see git log |

## Gate status

| Gate | Status | Evidence |
|---|---|---|
| Baseline @ c4775c8 (+ CAT-199/200 fixes) | GREEN | unit 2844 passed · integration 163 passed / 4 skipped · conformance 33 passed · UI vitest 165 passed (9 files) |
| Phase 1 integration gate | pending | — |
| CAT-197 complete | pending | — |
| CAT-198 complete | pending | — |

## How to run the suites

- Python: `POLARS_RTCOMPAT=1 .venv/bin/python -m pytest tests/unit -q` (also `tests/integration`, `tests/conformance`). System `python3` has no deps — use the repo `.venv`. No `pytest-xdist`, so no `-n`.
- UI: `cd ui && npx vitest run` (node environment; no jsdom / testing-library installed).

## Open issues filed by this run

| Ticket | What | State |
|---|---|---|
| CAT-199 | `_run()` helper in test_auth_cache/test_mcp_server used `asyncio.get_event_loop()` → 8 order-dependent unit failures | fixed `f1bae92`, in_review |
| CAT-200 | test_scheduler_ingestion_api.py payloads lacked now-required `write_mode` → 8 integration failures | fixed `3b69f0c`, in_review |

## Decisions taken unattended

1. **Baseline defects fixed before forking Phase 1** (CAT-199, CAT-200) so both worktrees start from a green suite and the gate is meaningful. Both are test-only changes; no production code and no assertions changed.
2. Hadron `GET /specs/{id}` needs the full UUID; the short `d45900dd` returns 400.

## Phase 2 recon (read-only, done while Phase 1 ran)

**CAT-197 / Rust "direct-DB path".** There is no DB path in `rust-flight`: `Cargo.toml` has no Postgres client. Today's path is:
(1) local HS256 JWT validation (`flight/auth.rs` `JwtValidator`, `SUPABASE_JWT_SECRET`, `FLIGHT_REQUIRE_AUTH`), used by both gRPC (`flight/server.rs`) and HTTP (`http/mod.rs` `validate_auth`);
(2) `groups/mod.rs` `GroupResolver`, which calls Python `GET /users/by-supabase-id/{id}/groups` with the caller's bearer and keeps a TTL cache (`GROUP_CACHE_TTL_SECONDS`), returning groups + `is_super_admin` for Shield.
Rust has **no API-key path**. "Direct-DB fallback" therefore means this local-JWT + group-resolver path, which stays behind the flag for one release.

**CAT-198 / AC-4 — security conflict.** Every domain publish is mirrored onto `events:all` (`core/event_hub.py:146`), but the Iceberg drain **excludes `events:auth` by default**. `config/settings.py:546` reads `EVENT_LOG_EXCLUDED_STREAMS`, default `"events:auth"`, with the comment: *"The query engine has no per-table ACL yet, so the Iceberg log is as visible as query-module access; auth events stay in the hot tier behind proper GBAC."* `query_event_log` (`mcp_server/server.py:~366`) takes a free WHERE clause with no per-user stream scoping. Lifting the exclusion would expose identity events (emails, who changed whose permissions) to every query-module user, which is a fail-open regression. Treat this as a spec/security conflict at CAT-198 time: issue ticket + evidence; don't just flip the default.
Also: `core/event_types.py:142` allowlists event types per stream (`events:auth` has only user.created/deleted/login/password_reset), so E must register its new types there.

## Merge log

_(Phase 1 merges recorded here: B merge SHA, C rebase+merge SHA.)_
