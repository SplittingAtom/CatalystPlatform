#!/bin/bash
# Runs ON compute1. 7c0c73f9 ac-1..4 through the BFF on claude's pod. $1 = admin JWT, $2 = claude JWT.
set -u
ADM="$1"; CLA="$2"; BFF=https://foundry.atom.splittingatom.io/bff; CT='Content-Type: application/json'; CID=3dc2bf53-689f-4878-bb4e-5a402c6938db; NS=catalyst-ws-a54d7c34ea
K="sudo kubectl exec -n catalyst deploy/api --"
kinds() { grep '^event:' "$1" | cut -d' ' -f2 | grep -v thinking | uniq | tr '\n' ' '; }
sse_text() { grep -A1 'event: text.delta' "$1" | grep '^data' | python3 -c 'import sys,json; print("".join(json.loads(l[6:])["delta"] for l in sys.stdin if l.startswith("data: ")))' | tr -d '\n' | cut -c1-120; }
field() { grep -A1 "event: $2" "$1" | grep '^data' | head -1 | cut -c7- | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('$3',''))"; }
turn_bg() { curl -s -N -m 500 -X POST $BFF/agents/$CID/sessions/$1/turns -H "Authorization: Bearer $CLA" -H "$CT" -d "{\"message\":$2}" > "$3" & }
wait_for() { for i in $(seq 1 120); do grep -q "event: $2" "$1" 2>/dev/null && return 0; sleep 2; done; return 1; }
answer() { curl -s -X POST $BFF/agents/$CID/sessions/$1/responses -H "Authorization: Bearer $CLA" -H "$CT" -d "$2"; }
echo "=== prep: user-workspace approval_mode=auto for claude; drop old user rules for the pod ==="
curl -s -o /dev/null -X PUT "$BFF/agents/settings/user?workspace_ref=foundry-demo" -H "Authorization: Bearer $CLA" -H "$CT" -d '{"approval_mode":"auto"}'
sudo kubectl exec -i supabase-db-0 -n catalyst -- psql -U supabase -d supabase -At -c "set search_path to compute,public; delete from tool_rules where scope='user' and workspace_ref='foundry-demo'" </dev/null | sed 's/^/rules cleanup: /'
echo "=== ac-1a: auto mode — lake INSERT via query_sql still prompts ==="
S1=$(curl -s -X POST $BFF/agents/$CID/sessions -H "Authorization: Bearer $CLA" -H "$CT" -d '{}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
turn_bg $S1 '"Use the catalyst MCP query_sql tool to run exactly this SQL and report the result: INSERT INTO sandbox.agents_e2e.probe (id) VALUES (1)"' /tmp/ap1.sse
wait_for /tmp/ap1.sse approval.recorded && echo "prompted: tool=$(field /tmp/ap1.sse approval.requested tool) reason=$(field /tmp/ap1.sse approval.requested reason) mode=$(field /tmp/ap1.sse approval.requested mode)"
AID=$(field /tmp/ap1.sse approval.requested approval_id); HASH=$(field /tmp/ap1.sse approval.recorded args_hash); echo "approval_id=$AID args_hash=${HASH:0:16}… expires_at=$(field /tmp/ap1.sse approval.recorded expires_at)"
echo "=== ac-4: tampered args_hash → rejected ==="; answer $S1 "{\"type\":\"approval\",\"approval_id\":\"$AID\",\"decision\":\"allow\",\"args_hash\":\"deadbeef$(printf '0%.0s' $(seq 1 56))\"}" -w ' HTTP%{http_code}'; echo
echo "deny with the right hash: $(answer $S1 "{\"type\":\"approval\",\"approval_id\":\"$AID\",\"decision\":\"deny\",\"args_hash\":\"$HASH\"}")"; wait; echo "turn1 events: $(kinds /tmp/ap1.sse)"
echo "=== ac-1b: ask-on-write — read-only MCP tool runs without prompting ==="
curl -s -o /dev/null -X PUT "$BFF/agents/settings/user?workspace_ref=foundry-demo" -H "Authorization: Bearer $CLA" -H "$CT" -d '{"approval_mode":"ask-on-write"}'
S2=$(curl -s -X POST $BFF/agents/$CID/sessions -H "Authorization: Bearer $CLA" -H "$CT" -d '{}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
curl -s -N -m 500 -X POST $BFF/agents/$CID/sessions/$S2/turns -H "Authorization: Bearer $CLA" -H "$CT" -d '{"message":"Use the catalyst MCP tool that lists namespaces (or catalogs) and tell me how many there are. Do not run SQL."}' > /tmp/ap2.sse; echo "events: $(kinds /tmp/ap2.sse)"; echo "tools: $(grep -A1 'event: tool.call' /tmp/ap2.sse | grep '^data' | cut -c7- | python3 -c 'import sys,json; print([json.loads(l)["tool"] for l in sys.stdin])')"
echo "=== ac-2: approve-and-remember → tool_rules row; next identical call unprompted ==="
S3=$(curl -s -X POST $BFF/agents/$CID/sessions -H "Authorization: Bearer $CLA" -H "$CT" -d '{}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
turn_bg $S3 '"Use the bash tool to run exactly: echo remember-me > /home/workspace/remember.txt && cat /home/workspace/remember.txt ; report the output"' /tmp/ap3.sse
wait_for /tmp/ap3.sse approval.recorded && echo "prompted for $(field /tmp/ap3.sse approval.requested tool)"; A3=$(field /tmp/ap3.sse approval.requested approval_id); H3=$(field /tmp/ap3.sse approval.recorded args_hash)
echo "approve+remember: $(answer $S3 "{\"type\":\"approval\",\"approval_id\":\"$A3\",\"decision\":\"allow\",\"args_hash\":\"$H3\",\"remember\":{\"scope\":\"user\"}}")"; wait; echo "turn events: $(kinds /tmp/ap3.sse) text=$(sse_text /tmp/ap3.sse)"
echo "tool_rules rows: $(sudo kubectl exec -i supabase-db-0 -n catalyst -- psql -U supabase -d supabase -At -c "set search_path to compute,public; select scope||':'||effect||':'||tool_glob from tool_rules where scope='user' and workspace_ref='foundry-demo'" </dev/null | tail -2 | tr '\n' ' ')"
curl -s -N -m 500 -X POST $BFF/agents/$CID/sessions/$S3/turns -H "Authorization: Bearer $CLA" -H "$CT" -d '{"message":"Use the bash tool again to run exactly: cat /home/workspace/remember.txt ; report the output"}' > /tmp/ap4.sse; echo "next bash call events: $(kinds /tmp/ap4.sse) text=$(sse_text /tmp/ap4.sse)"
echo "=== ac-3: TTL expiry → denied, visible turn end, agent.tool.expired ==="
sudo kubectl set env deployment/compute -n catalyst AGENTS_APPROVAL_TTL_SECONDS=45 >/dev/null; sudo kubectl rollout status deployment/compute -n catalyst --timeout=300s >/dev/null; echo "TTL set to 45s"
S4=$(curl -s -X POST $BFF/agents/$CID/sessions -H "Authorization: Bearer $CLA" -H "$CT" -d '{}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
T0=$(date +%s); curl -s -N -m 500 -X POST $BFF/agents/$CID/sessions/$S4/turns -H "Authorization: Bearer $CLA" -H "$CT" -d '{"message":"Use the bash tool to run exactly: rm -f /home/workspace/remember.txt ; report the result"}' > /tmp/ap5.sse; echo "unanswered turn took $(( $(date +%s) - T0 ))s; events: $(kinds /tmp/ap5.sse)"; grep -A1 'event: turn.end' /tmp/ap5.sse | tail -1 | cut -c1-200; echo "ttl in policy: $(field /tmp/ap5.sse approval.recorded ttl_seconds)s"
echo "approval row: $(sudo kubectl exec -i supabase-db-0 -n catalyst -- psql -U supabase -d supabase -At -c "set search_path to compute,public; select tool||':'||status from approval_requests where session_id='$S4'" </dev/null | tail -1)"
echo "events:compute agent.tool.*: $(sudo kubectl exec valkey-0 -n catalyst -- valkey-cli -n 1 XREVRANGE events:compute + - COUNT 40 </dev/null | grep -A1 '^event_type' | grep 'agent.tool' | sort | uniq -c | tr '\n' ' ')"
sudo kubectl set env deployment/compute -n catalyst AGENTS_APPROVAL_TTL_SECONDS=3600 >/dev/null; echo "TTL restored to 3600"
curl -s -o /dev/null -X PUT "$BFF/agents/settings/user?workspace_ref=foundry-demo" -H "Authorization: Bearer $CLA" -H "$CT" -d '{"approval_mode":null}'
