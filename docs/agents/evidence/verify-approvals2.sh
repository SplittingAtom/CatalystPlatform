#!/bin/bash
# Runs ON compute1. 7c0c73f9 ac-1b (read-only MCP unprompted) and ac-3 (TTL expiry) on claude's pod. $1 = admin JWT, $2 = claude JWT.
set -u
ADM="$1"; CLA="$2"; BFF=https://foundry.atom.splittingatom.io/bff; CT='Content-Type: application/json'; CID=3dc2bf53-689f-4878-bb4e-5a402c6938db; NS=catalyst-ws-a54d7c34ea
kinds() { grep '^event:' "$1" | cut -d' ' -f2 | grep -v thinking | uniq | tr '\n' ' '; }
sse_text() { grep -A1 'event: text.delta' "$1" | grep '^data' | python3 -c 'import sys,json; print("".join(json.loads(l[6:])["delta"] for l in sys.stdin if l.startswith("data: ")))' | tr -d '\n' | cut -c1-140; }
field() { grep -A1 "event: $2" "$1" | grep '^data' | head -1 | cut -c7- | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('$3',''))"; }
newsess() { curl -s -X POST $BFF/agents/$CID/sessions -H "Authorization: Bearer $CLA" -H "$CT" -d '{}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])'; }
echo "=== prep: ask-on-write, no user rules ==="
curl -s -o /dev/null -X PUT "$BFF/agents/settings/user?workspace_ref=foundry-demo" -H "Authorization: Bearer $CLA" -H "$CT" -d '{"approval_mode":"ask-on-write"}'
sudo kubectl exec -i supabase-db-0 -n catalyst -- psql -U supabase -d supabase -At -c "set search_path to compute,public; delete from tool_rules where scope='user' and workspace_ref='foundry-demo'" </dev/null | tail -1 | sed 's/^/rules: /'
echo "pod image: $(sudo kubectl get pods -n $NS -o jsonpath='{.items[0].spec.containers[0].image}' 2>/dev/null || echo stopped)"
echo "=== ac-1b: ask-on-write — read-only MCP tool runs without prompting ==="
S2=$(newsess); curl -s -N -m 500 -X POST $BFF/agents/$CID/sessions/$S2/turns -H "Authorization: Bearer $CLA" -H "$CT" -d '{"message":"Use the catalyst MCP list_namespaces tool and tell me how many namespaces there are. Do not run any SQL."}' > /tmp/ap2.sse
echo "events: $(kinds /tmp/ap2.sse)"; echo "tools: $(grep -A1 'event: tool.call' /tmp/ap2.sse | grep '^data' | cut -c7- | python3 -c 'import sys,json; print([json.loads(l)["tool"] for l in sys.stdin])') text=$(sse_text /tmp/ap2.sse)"
echo "=== ac-3: TTL 45s, unanswered approval → denied, visible turn end, agent.tool.expired ==="
sudo kubectl set env deployment/compute -n catalyst AGENTS_APPROVAL_TTL_SECONDS=45 >/dev/null; sudo kubectl rollout status deployment/compute -n catalyst --timeout=300s >/dev/null; echo "TTL set to 45s"
S4=$(newsess); T0=$(date +%s)
curl -s -N -m 500 -X POST $BFF/agents/$CID/sessions/$S4/turns -H "Authorization: Bearer $CLA" -H "$CT" -d '{"message":"Use the write tool to create the file /home/workspace/ttl-probe.txt containing the word probe. Then confirm."}' > /tmp/ap5.sse
echo "turn took $(( $(date +%s) - T0 ))s; events: $(kinds /tmp/ap5.sse); keepalives: $(grep -c '^: keepalive' /tmp/ap5.sse)"
echo "ttl shown to client: $(field /tmp/ap5.sse approval.recorded ttl_seconds)s | expired msg: $(field /tmp/ap5.sse approval.expired message)"; grep -A1 'event: turn.end' /tmp/ap5.sse | tail -1 | cut -c1-220
echo "approval row: $(sudo kubectl exec -i supabase-db-0 -n catalyst -- psql -U supabase -d supabase -At -c "set search_path to compute,public; select tool||':'||status||':'||coalesce(decided_at::text,'-') from approval_requests where session_id='$S4'" </dev/null | tail -1)"
echo "events:compute agent.tool.* (last 60): $(sudo kubectl exec valkey-0 -n catalyst -- valkey-cli -n 1 XREVRANGE events:compute + - COUNT 60 </dev/null | grep -A1 '^event_type' | grep '^agent.tool' | sort | uniq -c | tr '\n' ' ')"
echo "file not created (denied): $(sudo kubectl exec -n $NS deploy/ws-a54d7c34ea -- sh -c 'test -e /home/workspace/ttl-probe.txt && echo EXISTS || echo absent' </dev/null 2>/dev/null)"
sudo kubectl set env deployment/compute -n catalyst AGENTS_APPROVAL_TTL_SECONDS=3600 >/dev/null; echo "TTL restored to 3600"
curl -s -o /dev/null -X PUT "$BFF/agents/settings/user?workspace_ref=foundry-demo" -H "Authorization: Bearer $CLA" -H "$CT" -d '{"approval_mode":null}'
