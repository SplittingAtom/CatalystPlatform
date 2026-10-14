# User Service Foundations — run ledger

Brief: [`PROMPT.md`](PROMPT.md) · Spec: `d45900dd-24f2-42e1-b617-9b97269b94e2`
(source of truth `docs/specs/user-service-foundations.md`) · Agent id: `usf-builder`

## Current phase

**Phase 1 — B ║ C running in parallel worktrees.**

## Tickets

| Ticket | Stream | Status | Branch / worktree | Last commit |
|---|---|---|---|---|
| CAT-195 | B vocabulary + `authorize()` | ready → subagent | `usf/b-vocabulary` @ `../CatalystPlatform-usf-b` | — |
| CAT-196 | C IdentityProvider | ready → subagent | `usf/c-identity` @ `../CatalystPlatform-usf-c` | — |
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
| CAT-199 | `_run()` helper in test_auth_cache/test_mcp_server used `asyncio.get_event_loop()` → 8 order-dependent unit failures | fixed on integration branch (harness only) |
| CAT-200 | test_scheduler_ingestion_api.py payloads lacked now-required `write_mode` → 8 integration failures | fixed on integration branch (test data only) |

## Decisions taken unattended

1. **Baseline defects fixed before forking Phase 1** (CAT-199, CAT-200) so both worktrees start from a green suite and the gate is meaningful. Both are test-only changes; no production code and no assertions changed.
2. Hadron `GET /specs/{id}` needs the full UUID; the short `d45900dd` returns 400.

## Merge log

_(Phase 1 merges recorded here: B merge SHA, C rebase+merge SHA.)_
