# Wake-time materializer evidence — ticket 45224610

Date: 2026-10-01 · commits a82f489 + 857fbbe · api@sha256:a7073227… (compute/api/scheduler-worker digest-pinned), agent image v12 · member claude@ on pod 3dc2bf53 (ns catalyst-ws-a54d7c34ea), all calls through the BFF. Script: `verify-materialize.sh`.

```
=== prep: effective set for claude in foundry-demo (from the record) ===
[('data-steward', 'gallery'), ('lake-analyst', 'gallery'), ('narwhal-helper', 'workspace')]
claude user-global settings: {}
=== ac-1: stop, DELETE the PVC, wake via a turn → fresh PV holds agents + settings; one names-only event ===
pod: stopped
persistentvolumeclaim "ws-a54d7c34ea" deleted from catalyst-ws-a54d7c34ea namespace
pvcs now: 0
turn1: runtime.waking turn.started text.delta turn.end  | pod image: workspace-catalyst-agent-pi:v12
PV after wake:
agents: data-steward.md lake-analyst.md narwhal-helper.md 
manifest: {"v":1,"agents":["data-steward","lake-analyst","narwhal-helper"]}
settings.json: {"approval_mode":"ask-on-write","default_model":"catalyst/code","enabled_connections":[],"enabled_skills":[],"ui_prefs":{}}
agents/data-steward.md 1790831128;agents/lake-analyst.md 1790831128;agents/narwhal-helper.md 1790831128;settings.json 1790831128;
event: {"workspace_id": "3dc2bf53-689f-4878-bb4e-5a402c6938db", "runtime_type": "agent", "reason": "wake", "session_id": "b8d66e9d-37eb-40c4-8649-4b4e124c2f6d", "session_file": "absent", "agents": ["data-steward", "lake-analyst", "narwhal-helper"], "settings_keys": ["approval_mode", "default_model", "enabled_connections", "enabled_skills", "ui_prefs"], "env": ["OPENAI_BASE_URL", "OPENAI_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "CATALYST_MCP_URL", "CATALYST_API_URL", "CATALYST_FOUNDRY_API_URL", "CATALYST_API_KEY"], "written": 3, "unchanged": 0, "removed": 0, "settings": "written"}
event has values? NO
compute log: 2026-10-01 05:04:19,668 INFO services.compute.agents: materialized agent pod a54d7c34ea (wake): agents=['data-steward', 'lake-analyst', 'narwhal-helper'] settings=['approval_mode', 'default_model', 'e
=== ac-2: reserved registry still rejects CATALYST_* / gateway keys from admin env tiers ===
CATALYST_MCP_URL -> {"detail":"keys starting with 'CATALYST_' are reserved for system-injected variables and cannot be set."} 422

CATALYST_API_KEY -> {"detail":"keys starting with 'CATALYST_' are reserved for system-injected variables and cannot be set."} 422

CATALYST_FOUNDRY_API_URL -> {"detail":"keys starting with 'CATALYST_' are reserved for system-injected variables and cannot be set."} 422

OPENAI_API_KEY -> {"detail":"'OPENAI_API_KEY' is a reserved system-injected key (Model Gateway) and cannot be set as an environm

ANTHROPIC_BASE_URL -> {"detail":"'ANTHROPIC_BASE_URL' is a reserved system-injected key (Model Gateway) and cannot be set as an envi

control (allowed key) -> 201
cleanup delete: 204
=== ac-3: idempotent — stop (PVC kept) and wake again: nothing written, files untouched ===
pod: stopped
turn2: runtime.waking turn.started text.delta turn.end 
mtimes unchanged: yes
event: {"workspace_id": "3dc2bf53-689f-4878-bb4e-5a402c6938db", "runtime_type": "agent", "reason": "wake", "session_id": "432087e0-6d60-4f35-9393-79d912c6998b", "session_file": "absent", "agents": ["data-steward", "lake-analyst", "narwhal-helper"], "settings_keys": ["approval_mode", "default_model", "enabled_connections", "enabled_skills", "ui_prefs"], "env": ["OPENAI_BASE_URL", "OPENAI_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "CATALYST_MCP_URL", "CATALYST_API_URL", "CATALYST_FOUNDRY_API_URL", "CATALYST_API_KEY"], "written": 0, "unchanged": 3, "removed": 0, "settings": "unchanged"}
materialized events for this pod in the last 40: 2
=== extra: a turn on the already-running pod does not re-materialize ===
turn3: turn.started text.delta turn.end  | adapter materialize log lines before/after: 0/0
```

## Criteria
- ac-1 Fresh PV after wake: PVC deleted while stopped → the next turn recreated it, woke the pod on v12, and the PV held `.pi/agents/{data-steward,lake-analyst,narwhal-helper}.md` (gallery ∪ workspace set for claude), `.pi/agents/.materialized.json` and `.pi/settings.json` with the effective settings; exactly one `agent.runtime.materialized` event (agents, settings keys, system env NAMES, counts — no values). PASS
- ac-2 Reserved registry: `POST /bff/env` at the platform tier → 422 for `CATALYST_MCP_URL`, `CATALYST_API_KEY`, `CATALYST_FOUNDRY_API_URL`, `OPENAI_API_KEY`, `ANTHROPIC_BASE_URL`; a non-reserved control key → 201 (deleted afterwards). Unit guard pins every `AGENT_SYSTEM_ENV` name as reserved. PASS
- ac-3 Idempotent: stop (PVC kept) + wake again → `written 0, unchanged 3, settings unchanged`, file mtimes identical, one event per wake (2 events for 2 wakes); a turn on the already-running pod makes no materialize call. PASS

Design notes: the push is scoped to the pod OWNER (a super-admin running a turn never materializes their own agents onto someone else's PV); the pod's slug rule and settings allow-list are pinned to the platform models by `tests/unit/test_agent_materialize.py`; a failed push surfaces as a `notice` and the turn still runs on the pinned inline spec. Per-session Pi JSONL rebuild (`session_file: rebuilt`) remains the 6ab42b01 path and is reported in the event.
