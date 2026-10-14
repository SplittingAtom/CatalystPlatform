#!/bin/bash
# Runs ON compute1. Verifies 1b39b744 ac-1..3 against the live agent pod.
set -u
ID=0f7830f4-b26b-41fe-9363-00d2daa3d52c; NS=catalyst-ws-4255d26561; SVC=http://ws-4255d26561.$NS.svc.cluster.local:80
TOK="$1"
K="sudo kubectl exec -n catalyst deploy/api --"
echo "=== 0. wake via compute /agents/{id}/chat (headless one-shot, real model) ==="
$K curl -s -m 180 -X POST http://compute:8000/agents/$ID/chat -H "Authorization: Bearer $TOK" -H 'Content-Type: application/json' -d '{"messages":[{"role":"user","content":"Reply with exactly: pong"}]}' </dev/null | head -c 400; echo
echo "=== pod image ==="; sudo kubectl get pods -n $NS -o jsonpath='{.items[0].spec.containers[0].image} {.items[0].status.phase}'; echo
$K curl -s -m 10 $SVC/healthz </dev/null | head -c 300; echo
echo "=== 1. session + SSE turn (ac-1) ==="
SID=$($K curl -s -m 10 -X POST $SVC/sessions -H 'Content-Type: application/json' -d '{}' </dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])'); echo "session=$SID"
$K curl -s -N -m 180 -X POST $SVC/sessions/$SID/turns -H 'Content-Type: application/json' -d '{"message":"Reply with exactly five words about data lakes."}' </dev/null > /tmp/turn1.sse; grep -c 'event: text.delta' /tmp/turn1.sse | sed 's/^/text.delta events: /'; grep -A1 'event: turn.end' /tmp/turn1.sse | tail -1 | cut -c1-300; echo "assembled: $(grep -A1 'event: text.delta' /tmp/turn1.sse | grep '^data' | python3 -c 'import sys,json; print("".join(json.loads(l[6:])["delta"] for l in sys.stdin if l.startswith("data: ")))')"
echo "=== 2. tool call → approval.requested → /responses allow → resumes (ac-2) ==="
( $K curl -s -N -m 240 -X POST $SVC/sessions/$SID/turns -H 'Content-Type: application/json' -d '{"message":"Use the bash tool to run exactly this command and then tell me the output: echo approval-ok > /home/workspace/approval.txt && cat /home/workspace/approval.txt"}' </dev/null > /tmp/turn2.sse ) &
for i in $(seq 1 60); do sleep 2; if grep -q 'event: approval.requested' /tmp/turn2.sse 2>/dev/null; then break; fi; done
APR=$(grep -A1 'event: approval.requested' /tmp/turn2.sse | grep '^data' | head -1 | cut -c7-); echo "approval: $(echo "$APR" | cut -c1-260)"
AID=$(echo "$APR" | python3 -c 'import sys,json; print(json.load(sys.stdin)["approval_id"])'); echo "approval_id=$AID"
echo "second turn while parked -> $($K curl -s -o /dev/null -w '%{http_code}' -m 10 -X POST $SVC/sessions/$SID/turns -H 'Content-Type: application/json' -d '{"message":"x"}' </dev/null) (expect 409)"
$K curl -s -m 10 -X POST $SVC/sessions/$SID/responses -H 'Content-Type: application/json' -d "{\"type\":\"approval\",\"approval_id\":\"$AID\",\"decision\":\"allow\"}" </dev/null; echo
wait; echo "turn2 events: $(grep '^event:' /tmp/turn2.sse | cut -d' ' -f2 | tr '\n' ' ')"; grep -A1 'event: tool.result' /tmp/turn2.sse | tail -1 | cut -c1-240; grep -A1 'event: turn.end' /tmp/turn2.sse | tail -1 | cut -c1-200
echo "file in pod: $(sudo kubectl exec -n $NS deploy/ws-4255d26561 -- cat /home/workspace/approval.txt </dev/null 2>&1)"
echo "=== 3. two sessions interleave (ac-3) ==="
SA=$($K curl -s -m 10 -X POST $SVC/sessions -H 'Content-Type: application/json' -d '{}' </dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])'); SB=$($K curl -s -m 10 -X POST $SVC/sessions -H 'Content-Type: application/json' -d '{}' </dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
( $K curl -s -N -m 180 -X POST $SVC/sessions/$SA/turns -H 'Content-Type: application/json' -d '{"message":"Your name is ALPHA. Reply with exactly: I am ALPHA"}' </dev/null > /tmp/turnA.sse ) & ( $K curl -s -N -m 180 -X POST $SVC/sessions/$SB/turns -H 'Content-Type: application/json' -d '{"message":"Your name is BRAVO. Reply with exactly: I am BRAVO"}' </dev/null > /tmp/turnB.sse ) & wait
for f in A B; do echo "turn$f: sessions_in_stream=$(grep '^data' /tmp/turn$f.sse | python3 -c 'import sys,json; print(sorted({json.loads(l[6:])["session_id"][:8] for l in sys.stdin if l.startswith("data: ")}))') text=$(grep -A1 'event: text.delta' /tmp/turn$f.sse | grep '^data' | python3 -c 'import sys,json; print("".join(json.loads(l[6:])["delta"] for l in sys.stdin if l.startswith("data: ")))' | tr -d '\n' | cut -c1-60) end=$(grep -A1 'event: turn.end' /tmp/turn$f.sse | tail -1 | cut -c1-120)"; done
echo "SA=${SA:0:8} SB=${SB:0:8}"; $K curl -s -m 10 $SVC/healthz </dev/null | python3 -c 'import json,sys; print("sessions:", json.load(sys.stdin)["sessions"])'
echo "=== adapter log tail ==="; sudo kubectl logs -n $NS deploy/ws-4255d26561 --tail=12 2>&1 | cut -c1-180
