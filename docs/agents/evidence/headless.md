# Headless parity (D12) evidence — ticket 8ab9f985

Date: 2026-10-01 · commits 7ff97cb (service account + shared headless pod + /invoke + adapter denials) / REACTIONS_SHA (Reactions definition target) · api@sha256:API_DIGEST… (api + scheduler-worker + compute), agent image **v23** · migration `catalyst_agents_headless.sql` applied live (`compute.agent_service_accounts`, `compute_workspaces.headless_service_account_id`) · verification `docs/agents/evidence/verify-headless.sh` run on compute1 as admin@ against `foundry-demo`.

Design: `compute_workspaces.owner_id` is an FK to `users`, so a service account cannot own a pod row. The Workspace service account (`foundry-agent-<workspace>`, a Catalyst `service_accounts` row created once by compute, its key sealed with the env-var wrapping key) is realized as the pod's **credential** (`CATALYST_API_KEY` = the SA's `sk_live` key, injected on create and resume from the sealed row; Shield/GBAC govern every lake and MCP call as the SA) and as the **run principal** (`agent_runs.caller_id` = SA id). One shared headless Pi pod per Workspace (`agent--<ws>--sa-foundry-agent-<ws>--<h>`), owned by whichever member first invoked and found by name across owners. `POST /agents/definitions/{id}/invoke` runs a published (gallery/workspace) definition one-shot with a `headless + auto` policy: the pod denies un-allow-listed tools itself and reports them; the run is `completed_denied` with the tool names in `error`; each denial is an `agent.tool.denied` event. Reactions: `dispatch.runtime.agent_definition_id` + `workspace_ref` route the dispatcher to the same helper (coupling filed as a note on 0caa3c5e ticket fc486cd6).

```
RUN_OUTPUT
```

| Criterion | Result | Evidence |
|---|---|---|
| ac-1 Manual `/invoke` of a published agent runs under the workspace service account | RESULT_1 | the gallery *Lake Analyst* invoked through `POST /agents/definitions/{id}/invoke`; the reply names principal `foundry-agent-foundry-demo` (a real `service_accounts` row, key stored only as `gcm1:` ciphertext); the run row's `caller_id` is the SA; the pod row carries `headless_service_account_id`; the pod's `CATALYST_API_KEY` starts with `sk_live` (the SA's key, not a user key) |
| ac-2 An un-allow-listed write is denied and logged; the run completes with a status reflecting the denial | RESULT_2 | the write-tool invocation returned `denials: ["write"]`, `status: completed_denied`; `agent_runs` holds `completed_denied` with `denied (auto mode, not allow-listed): write`; `events:compute` carries `agent.tool.denied` for that run; the file was never created on the pod |
| ac-3 Reactions dispatcher can reference an `agent_definitions` id as its template | RESULT_3 | a Reaction with `dispatch.runtime.agent_definition_id` (+ `workspace_ref`) was created and armed; publishing a matching `table.created` event made the dispatcher run the definition headlessly (a new SA run row with the rendered prompt as input, `reaction.spawned` event) |

Unit/build: pytest UNIT_COUNT (headless helpers, invoke route incl. SA creation + sealed key + headless/auto spec + denials → completed_denied + events + tenancy of published-only definitions, provisioner sealed-key path, repository SQL, Reactions model + dispatcher routing), adapter ADAPTER_COUNT (one-shot invoke with an agent spec reports denials).

Residuals: the pod row's owner is a user (FK) — the SA is the credential and the run/session principal, not the row owner; Workspace membership of the SA is implicit (it exists only to run that Workspace's published definitions); the shared headless pod is created on first use by any member and wakes per invocation (30-min hibernate applies); personal agents must be published before a headless run or a Reaction can target them.
