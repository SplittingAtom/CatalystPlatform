# Approval pipeline evidence — ticket 7c0c73f9

Date: 2026-10-01 · commits 24e9f57 / ff043cd / ae0c6fd · api@sha256:e7aaed90… (compute, api, scheduler-worker digest-pinned), agent image v10 · member claude@ on pod 3dc2bf53 (ns catalyst-ws-a54d7c34ea), all calls through the BFF

Scripts: `verify-approvals.sh` (run 1: ac-1a, ac-4, ac-2), `verify-approvals2.sh` (run 2: ac-1b, ac-3 after the MCP-annotation + keepalive deploy), `verify-approvals3.sh` (run 3: ac-3 after the sweeper-event fix).

## Run 1 — auto mode still asks for a lake write (ac-1a), tampered hash → 409 (ac-4), approve-and-remember (ac-2)
```
=== prep: user-workspace approval_mode=auto for claude; drop old user rules for the pod ===
rules cleanup: SET
rules cleanup: DELETE 0
=== ac-1a: auto mode — lake INSERT via query_sql still prompts ===
prompted: tool=mcp__catalyst__query_sql reason=shared-lake write (DDL/DML) always asks mode=auto
approval_id=1ec69181-1727-4eb4-b1ec-d1bbbea5589d args_hash=79781a8906d62704… expires_at=2026-10-01T05:27:40.903040+00:00
=== ac-4: tampered args_hash → rejected ===
{"detail":"approval args_hash mismatch: the request shown does not match the record"}
deny with the right hash: {"approval_id":"1ec69181-1727-4eb4-b1ec-d1bbbea5589d","decision":"deny"}
turn1 events: runtime.waking turn.started tool.call approval.requested approval.recorded approval.resolved tool.result text.delta turn.end 
=== ac-1b: ask-on-write — read-only MCP tool runs without prompting ===
events: turn.started tool.call approval.requested approval.recorded 
tools: ['mcp__catalyst__list_namespaces']
=== ac-2: approve-and-remember → tool_rules row; next identical call unprompted ===
prompted for bash
approve+remember: {"approval_id":"a38747ed-bba6-44b6-bb31-8bcd6748bb9d","decision":"allow"}
turn events: turn.started tool.call approval.requested approval.recorded approval.resolved tool.result text.delta turn.end  text=Output:```remember-me```
tool_rules rows: SET user:allow:bash 
next bash call events: turn.started tool.call tool.result text.delta turn.end  text=Output:```remember-me```
=== ac-3: TTL expiry → denied, visible turn end, agent.tool.expired ===
```
Run 1's ac-1b and ac-3 steps were invalid: `list_namespaces` prompted because the platform MCP tools carried no annotations (fixed in ff043cd: `ToolAnnotations` on all 17 tools), and the ac-3 step reused `bash`, which ac-2 had just allow-listed. Both were rerun below.

## Run 2 — read-only MCP tool runs unprompted in ask-on-write (ac-1b); TTL expiry (ac-3, first pass)
```
=== prep: ask-on-write, no user rules ===
rules: DELETE 1
pod image: stopped
=== ac-1b: ask-on-write — read-only MCP tool runs without prompting ===
events: runtime.waking turn.started tool.call tool.result text.delta turn.end 
tools: ['mcp__catalyst__list_namespaces'] text=There are **35 namespaces** in the lake. Here they are:1. catalyst.system  2. default.raw  3. default.imported  4. sports.lahman_mlb  5. kag
=== ac-3: TTL 45s, unanswered approval → denied, visible turn end, agent.tool.expired ===
TTL set to 45s
turn took 50s; events: turn.started tool.call approval.requested approval.recorded tool.result text.delta approval.expired turn.end ; keepalives: 1
ttl shown to client: 45s | expired msg: approval for write expired after 45000 ms; the call was denied
data: {"session_id": "89a8cdda-b50f-4c98-aea7-43eba555605e", "turn_id": "71a9270e200141e0a36405c21141f766", "status": "expired", "usage": {"tokens_in": 6094, "tokens_out": 141}, "error": "an approval expired; the call wa
approval row: write:expired:2026-10-01 04:49:00.20255+00
events:compute agent.tool.* (last 60): 
file not created (denied): absent
TTL restored to 3600
```
ac-3 expired and denied correctly but **no `agent.tool.expired` reached events:compute**: the compute sweep (every 60 s) expired the row silently and the pod's later `approval.expired` report found it already settled. Fixed in ae0c6fd (sweep returns the rows it expired and emits one event each; the pod's late report stays silent).

## Run 3 — TTL expiry after the fix (ac-3)
```
TTL set to 45s
turn took 94s; events: turn.started tool.call approval.requested approval.recorded tool.result approval.expired turn.end ; keepalives: 1
ttl shown to client: 45s | expired msg: approval for write expired after 45000 ms; the call was denied
data: {"session_id": "5cecbf94-6bc8-4166-99d6-68d59a238c08", "turn_id": "3b9d0f0ad14747ed867fc30d7dcc62ef", "status": "expired", "error": "an approval expired; the turn was stopped", "usage": {"tokens_in": 0, "tokens_out
approval row: write:expired:2026-10-01 04:53:52.236477+00
events:compute agent.tool.* (last 60):       1 agent.tool.expired 
file not created (denied): absent
TTL restored to 3600
```

## Criteria
- ac-1 modes: `auto` still prompts for `query_sql` DML (ask floor, run 1); `ask-on-write` runs the read-only MCP tool `list_namespaces` unprompted (run 2). PASS
- ac-2 approve-and-remember: `tool_rules` row `user:allow:bash` written, next identical call runs without `approval.requested`. PASS
- ac-3 TTL: 45 s TTL → `approval.expired`, `turn.end status=expired`, row `write:expired`, file not created, exactly one `agent.tool.expired` on events:compute. PASS
- ac-4 HMAC: tampered `args_hash` → 409 `approval args_hash mismatch`; the correct hash is accepted. PASS

State restored afterwards: `AGENTS_APPROVAL_TTL_SECONDS=3600`, claude's user-workspace `approval_mode` null, user `tool_rules` for foundry-demo deleted.

Addendum 2026-10-01 (6c6717c5): Pi's built-in tools (read/grep/find/ls/bash/write/edit/powershell) carry no MCP annotations, so ask-on-write had been prompting for `read` as well; `BUILTIN_HINTS` in catalyst-policy.ts (agent image v18) rates the four read-only built-ins as such — explicit MCP hints still win and unknown tools stay destructive/open-world. See docs/agents/evidence/skills.md.
