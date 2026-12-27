# App Write Grants — host contract (per-tool opt-in)

Status: **proposed 2026-11-12**, owner-approved approach. Kobe side: **KOBE-642** (Hadron `kobe`, backlog; related KOBE-639).
Amends [SPEC.md](SPEC.md) §8 items 3–4 ("read-only tools only in v1").

## Problem

An MCP App's own `tools/call` runs under the **browser principal**: no run, no thread, no model
turn, never prompted. Kobe therefore allows an app only `readOnlyHint: true` tools
(`services/server/src/apps/decide.ts`: `checkAppTool` → `tool_not_read_only`, then
`appBridgeDecision` → `app_read_only`). That makes the Foundry **Runtimes** app's Start/Stop
buttons (CAT-249, `ui://foundry/runtimes`) dead in Kobe: they call `start_runtime` and
`stop_runtime`, which are writes.

Neither the protocol nor this server is the blocker: MCP Apps lets an app call any tool the host
permits, and none of the Foundry mutating tools set `_meta.ui`, so by the default visibility
(`["model", "app"]`) all twelve are app-visible today. The read-only rule is the only gate.
That is also why the fix must be an **explicit, narrow grant**, not "drop the rule".

## Rule

A team admin may grant **one app** permission to call **one write tool**. The grant key is

```
(team_id, connector_id, template_uri, tool_name)
```

e.g. `(t, foundry-mcp, ui://foundry/runtimes, stop_runtime)`. Ungranted writes stay refused,
exactly as today.

Binding to the template, not only the connector, matters: foundry-mcp serves several templates on one
connector. A grant for the Runtimes app does not let the Storage or Cluster Stats app call
`stop_runtime`.

## Decision order (amends Kobe MA5 at the `app_bridge` enforcement point)

1. Existing rules 1–3 unchanged: pinned and not drifted, app-visible, in the team's exposure,
   arguments ≤ 64 KiB and valid against the pinned `inputSchema`.
2. `readOnlyHint !== true` **and no matching grant** → deny (new reason `app_tool_not_granted`,
   replacing `tool_not_read_only` for this case).
3. Site deny → team deny → site/team **ask** → deny `app_no_prompt` (unchanged: a grant never
   overrides a deny or ask rule, and the browser principal is still never prompted).
4. Risk class: `read` → allow; anything else → allow **only if granted**, otherwise `app_read_only`.
5. User-scope rules are still never consulted.

A grant **cannot widen exposure**: with exposure `read_only`, or `custom` with the tool unticked,
the grant does nothing. The admin UI disables the grant checkbox in that state.

## Invalidation (grants must not outlive what the admin approved)

The grant stores the tool's pinned `inputSchema` hash and annotations, plus the template's pinned
`contentHash`. The grant is **cleared**, not just suspended, when:

- the tool drifts and is re-approved with a different `inputSchema` or annotations, or
- the template's `contentHash` changes (a re-pin), or
- the tool or template disappears from the connector, or the team connector is removed.

After clearing, the admin must grant again. The re-approval screen says so ("2 app write grants
will be removed").

## Admin UI (Team console → Connectors)

- Shown only in the **Write** column (KOBE-639) and only for tools that are app-visible and
  exposed: per app template, a checkbox "Allow `<app title>` to call this".
- `destructiveHint: true` (and unannotated tools, which Kobe treats as destructive) shows a
  warning line with the tool's annotations; granting needs an explicit confirm.
- Grant and revoke are written to the team audit log (actor, key, before/after).

## Audit and limits

- Every app call records `grant_id` (null for read-only allows) in the existing app-call audit
  event, so a write from an app is attributable to the admin who granted it.
- The existing per-app rate limit applies. Writes additionally share a tighter bucket
  (Kobe picks the value; suggestion: 10/min per member per app).

## Catalyst server side

No server change is required. Notes for app authors:

- An app must still do its own confirmation for destructive actions (the Runtimes app confirms
  Stop inline and sends `confirm_self=true`). The grant is the admin's consent. The in-app
  confirm is the member's.
- A refused call returns the host's reason. Apps show it inline and leave state unchanged (the
  Runtimes app already does this).
- Expected grants for the shipped apps: `ui://foundry/runtimes` and `ui://foundry/application-picker`
  → `start_runtime`, `stop_runtime`. No other shipped app calls a write tool.

## Acceptance (Kobe side)

1. Without a grant, the Runtimes app's Stop is refused with `app_tool_not_granted`, and the badge is
   unchanged.
2. With a `stop_runtime` grant on `ui://foundry/runtimes`, Stop works under the browser principal
   and the audit row carries the `grant_id`.
3. The same grant does not let another template on the connector call `stop_runtime`.
4. A team or site deny rule on `stop_runtime` still refuses, and an ask rule still refuses with
   `app_no_prompt`.
5. Exposure `read_only` makes the grant inert, and the UI disables the checkbox.
6. A re-pin of the template, or a re-approval with a changed schema or annotations, clears the
   grant, and the next call is refused.
7. Grant and revoke appear in the team audit log.
