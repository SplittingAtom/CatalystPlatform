# assistant-ui Thread evidence — ticket 0c3c9b67

Date: 2026-10-01 · commits 70ae45a / b9be18b / 390f686 · workspaces-app@sha256:a4cb3952… (digest-pinned; api/bff unchanged from aec79f83) · browser run as member claude@ on pod 3dc2bf53 (hibernated beforehand, user tool_rules cleared) with Playwright 1.61 against https://foundry.atom.splittingatom.io

Specs: `apps/workspaces/e2e/agents-thread.spec.ts` (this ticket) and `agents-skeleton.spec.ts` (regression), same config/credentials as the skeleton evidence.

```
  ✓  1 e2e/agents-skeleton.spec.ts:31:5 › ac-1: Agents is in the Foundry nav and the page renders with the tokens theme (2.8s)
  ✓  2 e2e/agents-skeleton.spec.ts:52:5 › ac-2: sessions list and search come from the record while the pod stays hibernated (2.8s)
  ✓  3 e2e/agents-skeleton.spec.ts:74:5 › ac-3: opening a session on a hibernated pod shows the waking state, then the reply streams (56.0s)
  ✓  4 e2e/agents-thread.spec.ts:42:5 › ac-1: text streams incrementally and a tool call renders with args summary and risk badge (5.9s)
  ✓  5 e2e/agents-thread.spec.ts:64:5 › ac-2: approval card — deny ends the call, allow+remember creates a rule so the next call runs unprompted (10.2s)
  ✓  6 e2e/agents-thread.spec.ts:98:5 › ac-3: a dropped SSE mid-turn resumes from the record without duplicating messages (6.7s)
  6 passed (1.4m)
rule created by ac-2: user allow write
approvals last 15m: write:denied, write:allowed, write:denied, write:allowed
```

| Criterion | Result | Evidence |
|---|---|---|
| ac-1 Streaming text appears incrementally; tool calls render with args summary and risk | PASS | the assistant message grew across >2 distinct lengths while streaming; the `mcp__catalyst__list_namespaces` tool card showed its args and the `read-only` badge; usage footer "last turn completed · N→M tokens" — `thread/thread-ac1-tool-and-stream.png` |
| ac-2 Approval card allow/deny resumes or ends the turn; remember creates a rule | PASS | first `write` → pending card (reason, `destructive · open-world` risk, expiry) → **Deny** → card `denied`, turn ended; second → **approve and remember** + **Allow** → card `allowed`, file written; third `write` ran with no card on its own assistant message; DB: `tool_rules user allow write` created (deleted afterwards), `approval_requests` write:denied, write:allowed — `thread/thread-ac2-approval-pending.png`, `thread/thread-ac2-remembered.png` |
| ac-3 Reconnect after a dropped SSE resumes the live turn without duplicating messages | PASS | 12-fact list turn; `context.setOffline(true)` for 4 s mid-stream cut the relay; the adapter followed the turn in the record (by `turn_id`) until `turn.end`: exactly one user and one assistant message, "END OF LIST" once, usage footer, and the same single exchange after a reload — `thread/thread-ac3-resumed.png` |

Unit/build: vitest 46 (adapter: cumulative content, meta, drop before/after turn.started, poll-failure tolerance keeping streamed content, abort stops polling, no identical re-yields, 4xx detail; thread model: parts + record grouping incl. open-turn flag; stream: typed transport errors, cancelled on abort; cards: SSR render), `tsc --noEmit` clean, `next build` clean.

Design notes: `useLocalRuntime(createCatalystAdapter)` + `AssistantRuntimeProvider`, Thread composed from primitives; approvals ride as `catalyst.approval` tool-call parts rendered by the inline card (Allow / Deny / approve-and-remember → `POST /responses` with the recorded `args_hash`); steer box posts `{type: "steer"}` while running; Stop cancels. Drops are typed (`transport: true` from the stream reader), never inferred from text; the record resume honours Stop/unmount, keeps streamed content while the record is unreachable and gives up after 5 failures. A session reopened mid-turn flags the open turn (`incomplete/other`) rather than claiming completion.
