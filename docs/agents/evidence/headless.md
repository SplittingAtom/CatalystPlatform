# Headless parity (D12) evidence — ticket 8ab9f985

> Kept because the headless path still exists; it goes with Reactions (CAT-401). The rest of `docs/agents/` was
> removed with the conversational agents (CAT-388), and so was `verify-headless.sh`, which used their definitions API.

Date: 2026-10-01 · commits 7ff97cb (service account + shared headless pod + /invoke + adapter denials) / 85bbffc + 30b738a (Reactions definition target) / f541ac2 (policy denials lifted into approval.resolved) / cb3c1f9 (long /invoke request timeout) / a747e98 (headless_service_account_id carried through the repository; resume re-injects the sealed SA key) · api@sha256:a7b972be… (api + scheduler-worker + compute), agent image **v24** · migration `catalyst_agents_headless.sql` applied live (`compute.agent_service_accounts`, `compute_workspaces.headless_service_account_id`) · verification `docs/agents/evidence/verify-headless.sh` run on compute1 as admin@ against `foundry-demo`.

Design: `compute_workspaces.owner_id` is an FK to `users`, so a service account cannot own a pod row. The Workspace service account (`foundry-agent-<workspace>`, a Catalyst `service_accounts` row created once by compute, its key sealed with the env-var wrapping key) is realized as the pod's **credential** (`CATALYST_API_KEY` = the SA's `sk_live` key, injected on create and resume from the sealed row; Shield/GBAC govern every lake and MCP call as the SA) and as the **run principal** (`agent_runs.caller_id` = SA id). One shared headless Pi pod per Workspace (`agent--<ws>--sa-foundry-agent-<ws>--<h>`), owned by whichever member first invoked and found by name across owners. `POST /agents/definitions/{id}/invoke` runs a published (gallery/workspace) definition one-shot with a `headless + auto` policy: the pod denies un-allow-listed tools itself and reports them; the run is `completed_denied` with the tool names in `error`; each denial is an `agent.tool.denied` event. Reactions: `dispatch.runtime.agent_definition_id` + `workspace_ref` route the dispatcher to the same helper (coupling filed as a note on 0caa3c5e ticket fc486cd6).

```
gallery definition lake-analyst: 5e8724f1-7cd2-4d48-848c-412443888b1b
=== ac-1: manual /invoke under the workspace service account ===
status: completed | principal: {'kind': 'service_account', 'service_account_id': '6d068f2e-61ac-4a90-9c6b-eded97790ea3', 'name': 'foundry-agent-foundry-demo'} | run: 6184d880-c84c-4092-929b-2f910fc65fd7 | output: HEADLESS-OK
service_accounts row: foundry-agent-foundry-demo 6d068f2e-61ac-4a90-9c6b-eded97790ea3
sealed key prefix: gcm1:
agent_runs row: completed caller=6d068f2e-61ac-4a90-9c6b-eded97790ea3 kind=invoke transcript=transcripts/6184d880-c84c-4092-929b-2f910fc65fd7.json
headless pod row: e76f21f97e catalyst-ws-e76f21f97e 6d068f2e-61ac-4a90-9c6b-eded97790ea3 agent--foundry-demo--sa-foundry-agent-foundry-demo--5474c146
pod CATALYST_API_KEY prefix: sk_live…
=== ac-2: un-allow-listed write denied + logged ===
writer definition (workspace): fcb6e300-e8dc-480c-abf5-cf6d3fcb1895
status: completed_denied | denials: ['write'] | run: 37ca526d-4a5e-4123-a2f1-7cbd178019bb | output: done
agent_runs row: completed_denied | denied (auto mode, not allow-listed): write
events:compute agent.tool.denied for this run: 3
file on the pod: absent
=== ac-3: a Reaction targets the definition ===
create reaction raw: {"id":"7faff2df-bc06-4c0e-9f9c-a21230797960","name":"headless-probe","description":"8ab9f985 ac-3","match":{"streams":["events:catalog"],"event_types":["table.created"],"subject_glob":"headless_probe.
reaction: 7faff2df-bc06-4c0e-9f9c-a21230797960
armed: 200
published event: 200
runs under the SA before/after: 17/18
newest SA run: completed kind=invoke started=2026-10-01 12:21:16.396963+00
reaction events:       5 reaction.armed       4 reaction.disarmed       5 reaction.spawned 
disarmed: 200
```

| Criterion | Result | Evidence |
|---|---|---|
| ac-1 Manual `/invoke` of a published agent runs under the workspace service account | PASS | the gallery *Lake Analyst* invoked through `POST /agents/definitions/{id}/invoke`; the reply names principal `foundry-agent-foundry-demo` (a real `service_accounts` row, key stored only as `gcm1:` ciphertext); the run row's `caller_id` is the SA; the pod row carries `headless_service_account_id`; the pod's `CATALYST_API_KEY` starts with `sk_live` (the SA's key, not a user key) |
| ac-2 An un-allow-listed write is denied and logged; the run completes with a status reflecting the denial | PASS | the write-tool invocation returned `denials: ["write"]`, `status: completed_denied`; `agent_runs` holds `completed_denied` with `denied (auto mode, not allow-listed): write`; `events:compute` carries `agent.tool.denied` for that run; the file was never created on the pod |
| ac-3 Reactions dispatcher can reference an `agent_definitions` id as its template | PASS | a Reaction with `dispatch.runtime.agent_definition_id` (+ `workspace_ref`) was created and armed; publishing a matching `table.created` event made the dispatcher run the definition headlessly (a new SA run row with the rendered prompt as input, `reaction.spawned` event) |

Unit/build: pytest 2803 passing (headless helpers, invoke route incl. SA creation + sealed key + headless/auto spec + denials → completed_denied + events + tenancy of published-only definitions, provisioner sealed-key path, repository SQL, Reactions model + dispatcher routing), adapter 141 passing (one-shot invoke with an agent spec reports denials).

Verification gotchas (fixed before this run; see RUN-LEDGER): the 30 s request-timeout middleware cut a cold-wake invoke short (now `AGENTS_INVOKE_TIMEOUT`, default 1800 s); the repository's explicit workspace select list dropped `headless_service_account_id`, so a RESUMED headless pod silently got the owner's personal `pk_live` key — the run above was taken after a hibernate so ac-1 proves the resume path injects the SA's `sk_live` key and clears the instance key id; `reaction.*` events live on `events:system`. The three `agent.tool.denied` events for one `write` denial are the agent retrying the tool; `denials` is the distinct tool set.

Security review (subagent, after the first PASS run) and fixes — commit 5c6b41e, redeployed as api@sha256:fe7c87a2…, verification rerun below the first run:

| Severity | Finding | Fix |
|---|---|---|
| CRITICAL | `headless_service_account_id` was a public `WorkspaceCreate` field: any caller with another Workspace's SA id could boot a pod holding that Workspace's sealed key | removed from the public model (pydantic drops it); only compute's in-process `_create_workspace(..., headless_service_account_id=)` may bind a pod; the provisioner opens the sealed key only when the sealed row's `workspace_ref` equals the pod's; `resolve_config` honours the binding only for agent Runtimes carrying a `workspace_ref` |
| HIGH | the Reactions dispatcher called the helper without a membership check (a non-member could run definitions under another Workspace's SA) | membership is enforced inside `invoke_definition_headless` for every caller; the dispatcher acts as the Reaction's real owner (looked up by id, email drives the Forgejo check, re-checked on every dispatch); Reactions targeting a definition require membership of `workspace_ref` at create and update |
| HIGH | the shared pod was found by NAME across owners, so a public create with the reserved name could squat it (prompts + definition specs proxied to an attacker's pod, or a DoS) | the lookup requires `workspace_ref` + `headless_service_account_id == SA` (only compute sets it); the reserved `agent--<ws>--sa-foundry-agent-*` name is refused (400) from the public create path |
| MEDIUM | SA get-or-create raced (ON CONFLICT DO UPDATE replaced the sealed row; a failed seal orphaned an SA with a live key) | `ON CONFLICT DO NOTHING RETURNING`; the loser revokes its SA and uses the winner; a failed seal revokes the SA |
| MEDIUM | the SA had no role, so headless lake calls would fail as unauthorised | `AGENTS_SERVICE_ACCOUNT_ROLE` (default `Viewer`, read-only) assigned at creation; the pre-existing `foundry-agent-foundry-demo` row was repaired live with the same role |
| LOW | the `/invoke` suffix timeout was global | only `/agents/*/invoke` paths get `AGENTS_INVOKE_TIMEOUT` |
| MEDIUM (accepted) | the SA key is the pod's env, so an allow-listed shell/read tool can print it | inherent to "the pod runs AS the SA" (same as every Runtime's instance key); mitigations are the default-deny headless policy (only allow-listed tools run), the read-only role, and the key being per-Workspace and revocable — recorded as a residual |

Verification rerun after the hardening (api@sha256:fe7c87a2…, pod hibernated first): ac-1 PASS (principal `foundry-agent-foundry-demo`, pod `CATALYST_API_KEY` prefix `sk_live`, `lake_key_id` NULL, SA role Viewer), ac-2 PASS (`completed_denied`, `denials: ['write']`, 3 `agent.tool.denied`, file absent), ac-3 PASS (Reaction created by its owner → dispatcher ran the definition as that owner → SA run `404874aa` completed, `reaction.spawned` on `events:system`).

Tenancy probes after the redeploy: `POST /workspaces` with the reserved headless name → 400; the OpenAPI schema of `WorkspaceCreate` no longer lists `headless_service_account_id`; unit tests `tests/unit/test_agent_headless_tenancy.py` cover the squatter row, the foreign-workspace sealed key, membership inside the helper, Reaction membership, the race, and the narrow timeout (suite 2812 passing).

Residuals: the pod row's owner is a user (FK) — the SA is the credential and the run/session principal, not the row owner; Workspace membership of the SA is implicit (it exists only to run that Workspace's published definitions); the shared headless pod is created on first use by any member and wakes per invocation (30-min hibernate applies); personal agents must be published before a headless run or a Reaction can target them.
