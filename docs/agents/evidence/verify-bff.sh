#!/bin/bash
# Runs ON compute1. Gate 1 / cc1ee5af ac-1..3 through the BFF → compute → pod path.
set -u
TOK="$1"; ID=0f7830f4-b26b-41fe-9363-00d2daa3d52c; NS=catalyst-ws-4255d26561
BFF=https://foundry.atom.splittingatom.io/bff/agents/$ID
K="sudo kubectl exec -n catalyst deploy/api --"
H="Authorization: Bearer $TOK"
echo "=== ac-3: bogus JWT → 401 at compute (in-cluster) and at the BFF ==="
echo -n "compute: "; $K curl -s -o /dev/null -w '%{http_code}\n' -X POST http://compute:8000/agents/$ID/sessions -H 'Authorization: Bearer bogus.jwt.value' -H 'Content-Type: application/json' -d '{}' </dev/null
echo -n "compute (no auth): "; $K curl -s -o /dev/null -w '%{http_code}\n' -X POST http://compute:8000/agents/$ID/sessions/s1/turns -H 'Content-Type: application/json' -d '{"message":"x"}' </dev/null
echo -n "bff: "; curl -s -o /dev/null -w '%{http_code}\n' -X POST $BFF/sessions -H 'Authorization: Bearer bogus.jwt.value' -H 'Content-Type: application/json' -d '{}'
echo "=== ac-2: hibernate the pod, then a turn through the BFF wakes it (runtime.waking first) ==="
echo -n "stop: "; $K curl -s -o /dev/null -w '%{http_code}\n' -X POST http://compute:8000/workspaces/$ID/stop -H "$H" </dev/null
for i in $(seq 1 30); do ST=$($K curl -s http://compute:8000/workspaces/$ID -H "$H" </dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["status"])'); [ "$ST" = "stopped" ] && break; sleep 3; done; echo "status before turn: $ST; pods in ns: $(sudo kubectl get pods -n $NS --no-headers 2>/dev/null | wc -l)"
SID=$(curl -s -X POST $BFF/sessions -H "$H" -H 'Content-Type: application/json' -d '{}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])'); echo "session (minted by compute, via BFF) = $SID"
T0=$(date +%s); curl -s -N -m 300 -X POST $BFF/sessions/$SID/turns -H "$H" -H 'Content-Type: application/json' -d '{"message":"Reply with exactly: woke and ready"}' > /tmp/bff-turn1.sse; echo "turn took $(( $(date +%s) - T0 ))s"
echo "events: $(grep '^event:' /tmp/bff-turn1.sse | cut -d' ' -f2 | uniq -c | tr -s ' ' | tr '\n' ' ')"
grep -A1 'event: runtime.waking' /tmp/bff-turn1.sse | tail -1 | cut -c1-160; echo "text: $(grep -A1 'event: text.delta' /tmp/bff-turn1.sse | grep '^data' | python3 -c 'import sys,json; print("".join(json.loads(l[6:])["delta"] for l in sys.stdin if l.startswith("data: ")))')"; grep -A1 'event: turn.end' /tmp/bff-turn1.sse | tail -1 | cut -c1-200
echo "=== ac-1: second turn through BFF streams (pod warm); resume check; direct pod not routable ==="
curl -s -N -m 300 -X POST $BFF/sessions/$SID/turns -H "$H" -H 'Content-Type: application/json' -d '{"message":"What did I ask you to reply with a moment ago? Quote it."}' > /tmp/bff-turn2.sse
echo "events: $(grep '^event:' /tmp/bff-turn2.sse | cut -d' ' -f2 | uniq -c | tr -s ' ' | tr '\n' ' ')"; echo "text: $(grep -A1 'event: text.delta' /tmp/bff-turn2.sse | grep '^data' | python3 -c 'import sys,json; print("".join(json.loads(l[6:])["delta"] for l in sys.stdin if l.startswith("data: ")))' | cut -c1-200)"
echo "GET session via BFF: $(curl -s $BFF/sessions/$SID -H "$H" | python3 -c 'import json,sys; d=json.load(sys.stdin); print({"process": d.get("process"), "turns": d.get("turns"), "messages": len(d.get("messages", []))})')"
echo "runs recorded (compute): $($K curl -s http://compute:8000/agents/$ID/runs?limit=3 -H "$H" </dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print([(r["kind"], r["status"], r["tokens_in"], r["tokens_out"]) for r in d["runs"][:3]])')"
echo "ingress objects in $NS: $(sudo kubectl get ingress -n $NS --no-headers 2>/dev/null | wc -l)"; echo -n "external pod host probe: "; curl -s -o /dev/null -w '%{http_code}\n' -m 10 https://ws-4255d26561.app.foundry.atom.splittingatom.io/healthz; echo -n "external svc-name probe: "; curl -s -o /dev/null -w '%{http_code}\n' -m 10 "https://foundry.atom.splittingatom.io/bff/agents/$ID/sessions/$SID" -H "$H"
echo "pod image: $(sudo kubectl get pods -n $NS -o jsonpath='{.items[0].spec.containers[0].image}')"
