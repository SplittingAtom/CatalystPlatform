# Hadron Work Management

Catalyst tracks its work in **Hadron**, a self-hosted ticket/spec system with a REST API designed for agent-driven workflows.

## Project Details

| Item | Value |
|------|-------|
| Project | `catalyst` |
| Ticket IDs | `CAT-1`, `CAT-2`, ... (usable anywhere a UUID is accepted) |
| Web UI | https://hadron.atom.splittingatom.io/projects/catalyst |
| API base | https://hadron.atom.splittingatom.io/api/v1/projects/catalyst |
| Auth | `X-API-Key` header with the project key (see `CLAUDE.md` — not duplicated here) |

> **Note:** The Catalyst Foundry (Workspaces) product is tracked in a **separate**
> Hadron project (`WS`) with its own API key and UUID-style ticket IDs.

## Connecting

Access is REST-only — plain `curl`, no MCP server or CLI to install:

```bash
export HADRON_API_URL=https://hadron.atom.splittingatom.io
export HADRON_PROJECT=catalyst
export HADRON_API_KEY=<project key from CLAUDE.md>
BASE="$HADRON_API_URL/api/v1/projects/$HADRON_PROJECT"
AUTH="X-API-Key: $HADRON_API_KEY"

curl -s -H "$AUTH" "$BASE/ignite?agent=<your-id>"
```

- Every request needs the `X-API-Key` header; `POST` requests also need `Content-Type: application/json`.
- All responses use a `{"data": ...}` envelope.
- The compact endpoint reference (~1 page, with exact request bodies) is served by the API itself:
  `curl -s $HADRON_API_URL/api/v1/agent-api`
- Onboarding guide: https://hadron.atom.splittingatom.io/api/v1/onboarding

## Agent Workflow

1. **Ignite** — start every session with `GET $BASE/ignite?agent=<your-id>`. It returns remembered project notes, your in-progress work, and the ready queue.
2. **Pick up work** — `GET $BASE/tickets/next` returns the highest-priority ready ticket (blocked tickets are skipped; `404 no ready tickets found` when the queue is empty). Claim it:
   ```bash
   curl -s -H "$AUTH" -H "Content-Type: application/json" \
     -X POST "$BASE/tickets/CAT-42/claim" \
     -d '{"agent_id": "...", "agent_provider": "..."}'
   ```
3. **Read the spec** — tickets link to specs; fetch with `GET $BASE/specs/<spec_id>` before writing code.
4. **Report as you go**:
   - `POST .../log {"message": "..."}` — progress log lines
   - `POST .../notes {"notes": "..."}` — durable notes on the ticket (e.g. PR links)
   - `POST .../criteria/ac-1 {"passed": true}` — acceptance-criteria check-offs
5. **Complete with evidence** — a `summary` is required:
   ```bash
   curl -s -H "$AUTH" -H "Content-Type: application/json" \
     -X POST "$BASE/tickets/CAT-42/complete" \
     -d '{"summary": "...", "commit_sha": "...", "verification": "..."}'
   ```
   Then record cost: `POST .../cost {"tokens_in": N, "tokens_out": N, "dollars": N}` (numbers, not strings).
6. **Avoid duplicates** — before filing new work, `GET $BASE/tickets/search?q=...`. If a similar ticket exists, update or link it (`POST .../links {"ticket_id": "...", "link_type": "duplicates"}`) instead. Always send an `Idempotency-Key` header on `POST $BASE/tickets`.
7. **Persist learnings** — durable conventions, gotchas, and decisions go to `POST $BASE/memories {"body": "..."}`; future agent sessions receive them via ignite.

## Lifecycle Gotchas

- **Backlog tickets can't be claimed directly.** Transition first:
  `POST $BASE/tickets/{id}/transition {"status": "ready"}`, then claim.
- **`complete` lands in `in_review`, not `done`.** A human reviews and moves the ticket to done; agents cannot. Once a ticket is in `in_review`, attach follow-up info (PR links, deploy notes) via `POST .../notes` rather than re-completing.
- **`complete` requires a `summary`** — calls without one are rejected.

## Conventions

- Reference ticket IDs (e.g. `CAT-181`) in commit messages, PR bodies, and Hadron notes so work is traceable in both directions.
- When a ticket ships, record the commit SHA and verification evidence on completion, and add the PR URL as a note once one is opened.
- File follow-up bugs discovered during a ticket as their own tickets and mention them in the completion summary (e.g. CAT-181 → CAT-182).
