# Data Ingestion — RUN LEDGER (Python track)

> Single source of truth for "where was I." Update before every /clear or session end.
> Resume protocol: read this file → read PROMPT.md → `GET $BASE/ignite?agent=ingestion-builder` → continue.

## Current state

- **Phase:** 0 (choke point & observability)
- **Ticket in flight:** CAT-152 (about to claim)
- **Branch:** TBD (will branch off `feat/foundry-session-refresh`? No — branch `feat/ingestion-phase-0` off `main`... decide: repo HEAD is on `feat/foundry-session-refresh` which is deployed-live but unpushed; ingestion work branches from that HEAD to include live state)
- **Last commit:** (none yet)
- **Session count:** 1 (started 2026-08-07)

## Gate status

| Gate | Status | Evidence |
|---|---|---|
| 0 | NOT STARTED | |
| 1 | not started | |
| 2 | not started | |
| 3 | not started | |
| 4 | not started | |
| 5 | not started | |
| 6 | not started | |
| Landing | not started | |

## Ticket status (CAT-152..172)

| Ticket | Phase | Status | Commit | Notes |
|---|---|---|---|---|
| CAT-152 | 0.1 choke point | ready | | |
| CAT-153 | 0.2 events | ready | | |
| CAT-154 | 0.3 silent skips | ready | | |
| CAT-155 | 0.4 IngestionConfig | ready | | |
| CAT-156 | 0.5 mode stamping | ready | | |
| CAT-157 | 1.1 upsert | backlog | | |
| CAT-158 | 1.2 evolution | backlog | | |
| CAT-159 | 2.1 limits/streaming | backlog | | |
| CAT-160 | 2.2 formats | backlog | | |
| CAT-161 | 2.3 rejects | backlog | | |
| CAT-162 | 3.1 incremental state | backlog | | |
| CAT-163 | 3.2 token encryption | backlog | | |
| CAT-164 | 4.0 cache TTL (Python, pre-split) | backlog | | must land before 165/166 |
| CAT-165 | 4.1 DoPut rust | backlog | track-rust | |
| CAT-166 | 4.2 DoPut clients/tests | backlog | track-rust | |
| CAT-167 | 5 drop-zone core | backlog | | |
| CAT-168 | 5 drop-zone sweep/setup | backlog | | |
| CAT-169 | 6 dlt spike (GATE) | backlog | | go/no-go on ticket; 170 hard-blocked on it |
| CAT-170 | 6 dlt engine | backlog | | |
| CAT-171 | 6 dlt surface | backlog | | |
| CAT-172 | 6 HA cutover | backlog | | |

## Open issue tickets (must all be complete before Landing Gate)

(none yet)

## Decisions taken unattended

- 2026-08-07: Spec fetch requires full UUID `ca722af2-9b18-4387-b627-a2606a893f1d` (short id → BAD_REQUEST). Saved locally as docs/ingestion/SPEC.md.

## Environment notes

- CAT-149 is in_progress by another agent (claude-fable-feature-store) — scheduler-worker env fix. DO NOT TOUCH but note: it affects scheduled-job execution env, relevant to Phase 3/6 live testing.
- Repo HEAD at session start: `0bda30e` on branch `feat/foundry-session-refresh` (clean tree).

## Soak tracking (Landing Gate step 7)

Not started.
