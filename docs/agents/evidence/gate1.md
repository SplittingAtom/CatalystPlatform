# Gate 1 evidence — Catalyst Agents Phase 1 (Substrate)

Date: 2026-10-01 · branch feat/catalyst-agents @ `1ce137d` · images: api@sha256:7ba905df…, workspaces-bff@sha256:40183c75…, workspace-catalyst-agent-pi:v4 · live pod 0f7830f4 (`agent--foundry-demo--admin-splittingatom-com--41859be7`, ns catalyst-ws-4255d26561)

| Gate 1 item | Result | Evidence |
|---|---|---|
| curl a turn through BFF → compute → pod | PASS | `POST /bff/agents/{id}/sessions/{sid}/turns` streamed turn.started → text.delta → turn.end{usage}; compute recorded runs (turn, completed, 3012/35) |
| text streams | PASS | 4–14 text.delta events per turn; assembled replies correct ("woke and ready", quoted on the next turn = session resumed by id) |
| tool call pauses on approval.requested, resumes after POST /responses | PASS | via BFF: approval.requested{tool: bash} → POST /responses {allow} → approval.resolved → tool.call/tool.result → turn.end; /home/workspace/gate1.txt = gate1-bff-ok |
| pod hibernates (30 min default, run-aware) and wakes on the next turn | PASS | 751b402f: idle_timeout_minutes=1 → stopped (PVC kept) + agent.runtime.hibernated; cc1ee5af: stopped pod → turn via BFF emitted runtime.waking then the turn (41 s); agent.runtime.woke{wake_ms} |
| direct pod access not routable | PASS | 0 Ingress objects in the pod namespace; external host probe 404; pod reachable only via ClusterIP from compute; bogus JWT → 401 at compute and BFF |

## Raw transcripts

### verify-driver.sh (pod-level, 1b39b744)
```
=== 0. wake via compute /agents/{id}/chat (headless one-shot, real model) ===
{"message":{"role":"assistant","content":"pong"},"tokens_in":2981,"tokens_out":13,"run_id":"d3bd1458-95d3-43d0-aed5-8c9fa80c942e","session_id":"053c7220154e44eb9af35f062cca807a"}
=== pod image ===
git.atom.splittingatom.io/catalyst-containers/workspace-catalyst-agent-pi:v3 Running
{"status":"ok","agent":"catalyst-agent-pi","adapter_version":"0.1.0","pi":{"version":"0.99.2","ok":true,"error":null},"config":{"ok":true,"error":null,"files":["models.json","mcp.json","settings.json","AGENTS.md"],"agent_dir":"/opt/pi/agent"},"default_model":"catalyst/code","sessions":{"known":0,"li
=== 1. session + SSE turn (ac-1) ===
session=462a8469ce2040da9e0a158d07e4aa7f
text.delta events: 8
data: {"session_id": "462a8469ce2040da9e0a158d07e4aa7f", "turn_id": "cc5306ac8a654ae3ae0d6c023133f679", "status": "completed", "usage": {"tokens_in": 2985, "tokens_out": 19}}
assembled: Data lakes store diverse, scalable data.
=== 2. tool call → approval.requested → /responses allow → resumes (ac-2) ===
approval: {"session_id": "462a8469ce2040da9e0a158d07e4aa7f", "turn_id": "d579159fe1124f1bbdd8444cc4038986", "approval_id": "a1238941-7a9f-425d-9dbe-59e3b31d5fa5", "tool": "bash", "args": {"command": "echo approval-ok > /home/workspace/approval.txt && cat /home/workspace
approval_id=a1238941-7a9f-425d-9dbe-59e3b31d5fa5
second turn while parked -> 409 (expect 409)
{"approval_id":"a1238941-7a9f-425d-9dbe-59e3b31d5fa5","decision":"allow"}
turn2 events: turn.started thinking.delta thinking.delta thinking.delta thinking.delta thinking.delta thinking.delta thinking.delta thinking.delta thinking.delta thinking.delta thinking.delta thinking.delta thinking.delta thinking.delta thinking.delta thinking.delta thinking.delta thinking.delta thi
data: {"session_id": "462a8469ce2040da9e0a158d07e4aa7f", "turn_id": "d579159fe1124f1bbdd8444cc4038986", "tool_call_id": "7204fa59-f31d-4d61-8111-11434d3a539e", "tool": "bash", "result": {"content": [{"type": "text", "text": "approval-ok\n"}
data: {"session_id": "462a8469ce2040da9e0a158d07e4aa7f", "turn_id": "d579159fe1124f1bbdd8444cc4038986", "status": "completed", "usage": {"tokens_in": 6183, "tokens_out": 85}}
file in pod: approval-ok
=== 3. two sessions interleave (ac-3) ===
turnA: sessions_in_stream=['ce19fad0'] text=I am ALPHA end=data: {"session_id": "ce19fad052db49c7b94240cc725fa861", "turn_id": "372ce2f700924a31b0cf3f67571de00b", "status": "compl
turnB: sessions_in_stream=['23913011'] text=I am BRAVO end=data: {"session_id": "2391301121a4445bb972c7c12c73c93f", "turn_id": "5fa5735353934298a36886b0e816f40d", "status": "compl
SA=ce19fad0 SB=23913011
sessions: {'known': 3, 'live_processes': 3, 'max_processes': 8}
=== adapter log tail ===
catalyst-agent-pi: starting foundry-agent-adapter on 0.0.0.0:8099
```

### verify-bff.sh (BFF-level, cc1ee5af)
```
=== ac-3: bogus JWT → 401 at compute (in-cluster) and at the BFF ===
compute: 401
compute (no auth): 401
bff: 401
=== ac-2: hibernate the pod, then a turn through the BFF wakes it (runtime.waking first) ===
stop: 200
status before turn: stopped; pods in ns: 1
session (minted by compute, via BFF) = 102c0b85eee14becb8bb2a0095fb6570
turn took 41s
events:  1 runtime.waking  1 turn.started  25 thinking.delta  4 text.delta  1 turn.end 
data: {"agent_id": "0f7830f4-b26b-41fe-9363-00d2daa3d52c", "session_id": "102c0b85eee14becb8bb2a0095fb6570", "status": "stopped"}
text: woke and ready
data: {"session_id": "102c0b85eee14becb8bb2a0095fb6570", "turn_id": "eca16414ca68496e9845d8346513a5ac", "status": "completed", "usage": {"tokens_in": 2983, "tokens_out": 31}}
=== ac-1: second turn through BFF streams (pod warm); resume check; direct pod not routable ===
events:  1 turn.started  19 thinking.delta  14 text.delta  1 turn.end 
text: You asked me to reply with exactly: "woke and ready"
GET session via BFF: {'process': 'live', 'turns': 2, 'messages': 5}
runs recorded (compute): [('turn', 'completed', 3012, 35), ('turn', 'completed', 2983, 31), ('chat', 'completed', 2981, 13)]
ingress objects in catalyst-ws-4255d26561: 0
external pod host probe: 404
external svc-name probe: 200
pod image: git.atom.splittingatom.io/catalyst-containers/workspace-catalyst-agent-pi:v4
```
