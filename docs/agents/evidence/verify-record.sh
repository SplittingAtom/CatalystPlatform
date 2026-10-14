#!/bin/bash
# Runs ON compute1. 6ab42b01 ac-1..3 through the BFF against the live agent pod.
set -u
TOK="$1"; ID=0f7830f4-b26b-41fe-9363-00d2daa3d52c; NS=catalyst-ws-4255d26561
BFF=https://foundry.atom.splittingatom.io/bff/agents/$ID; H="Authorization: Bearer $TOK"; CT='Content-Type: application/json'
K="sudo kubectl exec -n catalyst deploy/api --"
sse_text() { grep -A1 'event: text.delta' "$1" | grep '^data' | python3 -c 'import sys,json; print("".join(json.loads(l[6:])["delta"] for l in sys.stdin if l.startswith("data: ")))' | tr -d '\n'; }
sse_kinds() { grep '^event:' "$1" | cut -d' ' -f2 | grep -v thinking | uniq | tr '\n' ' '; }
echo "=== setup: a session with two turns (record) ==="
SID=$(curl -s -X POST $BFF/sessions -H "$H" -H "$CT" -d '{"agent":{"title":"record test"}}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])'); echo "session=$SID"
curl -s -N -m 300 -X POST $BFF/sessions/$SID/turns -H "$H" -H "$CT" -d '{"message":"My favourite animal is the narwhal. Reply with exactly: noted"}' > /tmp/rec1.sse; echo "turn1: $(sse_kinds /tmp/rec1.sse) text=$(sse_text /tmp/rec1.sse)"
curl -s -N -m 300 -X POST $BFF/sessions/$SID/turns -H "$H" -H "$CT" -d '{"message":"Reply with exactly one word: walrus"}' > /tmp/rec2.sse; echo "turn2: $(sse_kinds /tmp/rec2.sse) text=$(sse_text /tmp/rec2.sse)"
echo "=== ac-1: hibernate the pod, then list/search/get via BFF without waking ==="
$K curl -s -o /dev/null -w 'stop %{http_code}\n' -X POST http://compute:8000/workspaces/$ID/stop -H "$H" </dev/null
for i in $(seq 1 30); do ST=$($K curl -s http://compute:8000/workspaces/$ID -H "$H" </dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["status"])'); [ "$ST" = "stopped" ] && break; sleep 3; done; echo "status: $ST"
LAST_EVT=$(sudo kubectl exec valkey-0 -n catalyst -- valkey-cli -n 1 XREVRANGE events:compute + - COUNT 1 </dev/null | head -1)
echo "list: $(curl -s $BFF/sessions -H "$H" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["agent_status"], [ (s["id"][:8], s["title"]) for s in d["sessions"][:3]])')"
echo "search walrus: $(curl -s "$BFF/sessions/search?q=walrus" -H "$H" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(len(d["hits"]), "hits; first:", d["hits"][0]["session_id"][:8] if d["hits"] else None, d["hits"][0]["content"] if d["hits"] else None)')"
echo "get: $(curl -s $BFF/sessions/$SID -H "$H" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["process"], d["agent_status"], [m["kind"] for m in d["messages"]])')"
sleep 5; echo "pod still stopped: $($K curl -s http://compute:8000/workspaces/$ID -H "$H" </dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["status"])') | new events since browse: $(sudo kubectl exec valkey-0 -n catalyst -- valkey-cli -n 1 XREVRANGE events:compute + - COUNT 5 </dev/null | grep -A1 event_type | grep -c 'agent.runtime.woke' )"
echo "=== ac-2: delete the PVC (pod stopped), then a turn resumes with context ==="
sudo kubectl delete pvc --all -n $NS --wait=true --timeout=120s 2>&1 | tail -1; echo "pvcs now: $(sudo kubectl get pvc -n $NS --no-headers 2>/dev/null | wc -l)"
curl -s -N -m 400 -X POST $BFF/sessions/$SID/turns -H "$H" -H "$CT" -d '{"message":"What is my favourite animal? Answer with just the animal name."}' > /tmp/rec3.sse; echo "turn3: $(sse_kinds /tmp/rec3.sse) text=$(sse_text /tmp/rec3.sse)"
echo "pvcs after wake: $(sudo kubectl get pvc -n $NS --no-headers 2>/dev/null | wc -l) | pod image: $(sudo kubectl get pods -n $NS -o jsonpath='{.items[0].spec.containers[0].image}')"
echo "adapter log (rebuild): $(sudo kubectl logs -n $NS deploy/ws-4255d26561 2>/dev/null | grep -i 'rebuilt' | tail -1 | cut -c1-160)"
echo "compute log (rebuild): $(sudo kubectl logs -n catalyst deploy/compute --since=10m 2>/dev/null | grep -i 'rebuilt pod session' | tail -1 | cut -c1-160)"
echo "=== ac-3: fork from a mid-session message ==="
MID=$(curl -s $BFF/sessions/$SID -H "$H" | python3 -c 'import json,sys; ms=json.load(sys.stdin)["messages"]; ends=[m for m in ms if m["kind"]=="event"]; print(ends[0]["id"])')
CHILD=$(curl -s -X POST $BFF/sessions/$SID/fork -H "$H" -H "$CT" -d "{\"from_message_id\":\"$MID\"}" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["id"], d["forked_from_message_id"], d["title"])'); echo "fork: $CHILD"
CID=${CHILD%% *}
echo "child messages: $(curl -s $BFF/sessions/$CID -H "$H" | python3 -c 'import json,sys; d=json.load(sys.stdin); print([m["kind"] for m in d["messages"]], "| parent chain ok:", all(d["messages"][i]["parent_message_id"]==d["messages"][i-1]["id"] for i in range(1,len(d["messages"]))))')"
curl -s -N -m 300 -X POST $BFF/sessions/$CID/turns -H "$H" -H "$CT" -d '{"message":"What is my favourite animal? Just the name."}' > /tmp/rec4.sse; echo "child turn: $(sse_kinds /tmp/rec4.sse) text=$(sse_text /tmp/rec4.sse)"
echo "parent untouched: $(curl -s $BFF/sessions/$SID -H "$H" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)["messages"]), "messages")") | child: $(curl -s $BFF/sessions/$CID -H "$H" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)["messages"]), "messages")")"
echo "=== record in Postgres ==="; sudo kubectl exec -i supabase-db-0 -n catalyst -- psql -U supabase -d supabase -At -c "set search_path to compute,public; select s.id::text, s.title, s.forked_from_message_id is not null as forked, count(m.id) as msgs, sum(case when m.blob_ref is not null then 1 else 0 end) as blobs from agent_sessions s left join agent_messages m on m.session_id=s.id where s.id in ('$SID','$CID') group by s.id, s.title, s.forked_from_message_id" </dev/null
