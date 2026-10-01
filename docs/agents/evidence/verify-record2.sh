#!/bin/bash
# Runs ON compute1. 6ab42b01 ac-2/ac-3 against an EXISTING recorded session whose PVC is gone.
set -u
TOK="$1"; SID="$2"; ID=0f7830f4-b26b-41fe-9363-00d2daa3d52c; NS=catalyst-ws-4255d26561
BFF=https://foundry.atom.splittingatom.io/bff/agents/$ID; H="Authorization: Bearer $TOK"; CT='Content-Type: application/json'
K="sudo kubectl exec -n catalyst deploy/api --"
sse_text() { grep -A1 'event: text.delta' "$1" | grep '^data' | python3 -c 'import sys,json; print("".join(json.loads(l[6:])["delta"] for l in sys.stdin if l.startswith("data: ")))' | tr -d '\n'; }
sse_kinds() { grep '^event:' "$1" | cut -d' ' -f2 | grep -v thinking | uniq | tr '\n' ' '; }
msgs() { curl -s "$BFF/sessions/$1" -H "$H" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(len(d["messages"]))'; }
echo "=== ac-2: pod stopped + no PVC → a turn resumes with context ==="
echo "pre: status=$($K curl -s http://compute:8000/workspaces/$ID -H "$H" </dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["status"])') pvcs=$(sudo kubectl get pvc -n $NS --no-headers 2>/dev/null | wc -l) record msgs=$(msgs $SID)"
curl -s -N -m 400 -X POST $BFF/sessions/$SID/turns -H "$H" -H "$CT" -d '{"message":"What is my favourite animal? Answer with just the animal name."}' > /tmp/rec3.sse; echo "turn: $(sse_kinds /tmp/rec3.sse) text=$(sse_text /tmp/rec3.sse)"; grep -A1 'event: error' /tmp/rec3.sse | tail -1 | cut -c1-200
echo "post: pvcs=$(sudo kubectl get pvc -n $NS --no-headers 2>/dev/null | wc -l) pod=$(sudo kubectl get pods -n $NS -o jsonpath='{.items[0].status.phase} {.items[0].spec.containers[0].image}' 2>/dev/null)"
echo "adapter log: $(sudo kubectl logs -n $NS deploy/ws-4255d26561 2>/dev/null | grep -i 'rebuilt' | tail -1 | cut -c1-160)"
echo "compute log: $(sudo kubectl logs -n catalyst deploy/compute --since=10m 2>/dev/null | grep -i 'rebuilt pod session' | tail -1 | cut -c1-160)"
echo "pv file in pod: $(sudo kubectl exec -n $NS deploy/ws-4255d26561 -- sh -c 'ls /home/workspace/.pi/sessions/ 2>/dev/null | head -3' </dev/null 2>/dev/null | tr '\n' ' ')"
echo "=== ac-3: fork from a mid-session message ==="
MID=$(curl -s $BFF/sessions/$SID -H "$H" | python3 -c 'import json,sys; ms=json.load(sys.stdin)["messages"]; ends=[m for m in ms if m["kind"]=="event"]; print(ends[0]["id"])')
CHILD=$(curl -s -X POST $BFF/sessions/$SID/fork -H "$H" -H "$CT" -d "{\"from_message_id\":\"$MID\"}" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["id"], d["forked_from_message_id"], d["title"])'); echo "fork: $CHILD"; CID=${CHILD%% *}
echo "child record: $(curl -s $BFF/sessions/$CID -H "$H" | python3 -c 'import json,sys; d=json.load(sys.stdin); print([m["kind"] for m in d["messages"]], "| chain ok:", all(d["messages"][i]["parent_message_id"]==d["messages"][i-1]["id"] for i in range(1,len(d["messages"]))))')"
curl -s -N -m 300 -X POST $BFF/sessions/$CID/turns -H "$H" -H "$CT" -d '{"message":"What is my favourite animal? Just the name."}' > /tmp/rec4.sse; echo "child turn: $(sse_kinds /tmp/rec4.sse) text=$(sse_text /tmp/rec4.sse)"; grep -A1 'event: error' /tmp/rec4.sse | tail -1 | cut -c1-200
echo "parent msgs=$(msgs $SID) child msgs=$(msgs $CID)"
echo "=== record in Postgres ==="; sudo kubectl exec -i supabase-db-0 -n catalyst -- psql -U supabase -d supabase -At -c "set search_path to compute,public; select left(s.id::text,8), s.title, s.forked_from_message_id is not null as forked, count(m.id) as msgs, sum(case when m.blob_ref is not null then 1 else 0 end) as blobs from agent_sessions s left join agent_messages m on m.session_id=s.id where s.id in ('$SID','$CID') group by s.id, s.title, s.forked_from_message_id" </dev/null
