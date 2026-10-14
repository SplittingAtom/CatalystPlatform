# Session record evidence — ticket 6ab42b01

Date: 2026-10-01 · commits d0e1ef3 (record) + 81fa2f6 (adapter rebuild) + 77bf368 (PVC resume fix) · api@sha256:938be4f2…, bff@sha256:5c246828…, agent image v5 · pod 0f7830f4 (ns catalyst-ws-4255d26561)

## Run 1 (ac-1 pass; ac-2 exposed the resume-on-missing-PVC wedge, fixed in 77bf368)
```
=== setup: a session with two turns (record) ===
session=32b36ba0-8d66-4eae-bf0c-afb47fd5351e
turn1: runtime.waking turn.started text.delta turn.end  text=noted
turn2: turn.started text.delta turn.end  text=walrus
=== ac-1: hibernate the pod, then list/search/get via BFF without waking ===
stop 200
status: stopped
list: stopped [('32b36ba0', 'record test')]
search walrus: 2 hits; first: 32b36ba0 {'text': 'walrus'}
get: hibernated stopped ['text', 'text', 'event', 'text', 'text', 'event']
pod still stopped: stopped | new events since browse: 0
=== ac-2: delete the PVC (pod stopped), then a turn resumes with context ===
persistentvolumeclaim "ws-4255d26561" deleted from catalyst-ws-4255d26561 namespace
pvcs now: 0
turn3: runtime.waking error  text=
pvcs after wake: 0 | pod image: git.atom.splittingatom.io/catalyst-containers/workspace-catalyst-agent-pi:v5
adapter log (rebuild): 
compute log (rebuild): 
=== ac-3: fork from a mid-session message ===
fork: ad79c545-8450-4085-9b95-b52533ce5fd2 525a50f9-2e77-43b8-9618-83592fda5433 Fork of record test
child messages: ['text', 'text', 'event'] | parent chain ok: True
child turn: runtime.waking error  text=
/tmp/verify-record.sh: line 33: syntax error near unexpected token `len'
/tmp/verify-record.sh: line 33: `echo "parent untouched: $(curl -s $BFF/sessions/$SID -H "$H" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)["messages"]), "messages")") | child: $(curl -s $BFF/sessions/$CID -H "$H" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)["message
```

## Run 2 after the fix (ac-2, ac-3 pass)
```
=== ac-2: pod stopped + no PVC → a turn resumes with context ===
pre: status=stopped pvcs=0 record msgs=7
turn: runtime.waking turn.started text.delta turn.end  text=narwhal
post: pvcs=1 pod=Running git.atom.splittingatom.io/catalyst-containers/workspace-catalyst-agent-pi:v5
adapter log: 
compute log: 2026-10-01 03:31:08,997 INFO services.compute.agents: rebuilt pod session 32b36ba0-8d66-4eae-bf0c-afb47fd5351e from the record (5 messages)
pv file in pod: 2026-10-01T03-32-17-704Z_32b36ba0-8d66-4eae-bf0c-afb47fd5351e.jsonl 
=== ac-3: fork from a mid-session message ===
fork: f6010a0f-5d04-45df-89f6-a1c757ffd88a 525a50f9-2e77-43b8-9618-83592fda5433 Fork of record test
child record: ['text', 'text', 'event'] | chain ok: True
child turn: turn.started text.delta turn.end  text=narwhal
parent msgs=10 child msgs=6
=== record in Postgres ===
SET
32b36ba0|record test|f|10|0
f6010a0f|Fork of record test|t|6|0
```
