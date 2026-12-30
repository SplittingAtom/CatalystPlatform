#!/usr/bin/env bash
# 8ab9f985 — headless parity (D12), live verification. Run on compute1 (sudo kubectl):
#   ac-1 manual /invoke of a published agent runs under the workspace service account
#   ac-2 an un-allow-listed write is denied and logged; the run status reflects it
#   ac-3 a Reaction can reference an agent_definitions id as its template
set -u
: "${CATALYST_ADMIN_PASSWORD:?set CATALYST_ADMIN_PASSWORD}"
WS=foundry-demo
K="sudo kubectl exec -n catalyst deploy/api --"
SQL() { sudo kubectl exec -n catalyst supabase-db-0 -- psql -U supabase -d supabase -At -c "set search_path=compute,public; $1" | tail -n +2; }
ADM=$(curl -s -X POST https://catalyst-api.atom.splittingatom.io/auth/login -H 'Content-Type: application/json' -d '{"email":"admin@splittingatom.com","password":"'"$CATALYST_ADMIN_PASSWORD"'"}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
C() { $K curl -s -H "Authorization: Bearer $ADM" -H 'Content-Type: application/json' "$@" </dev/null; }
DEF=$(C "http://compute:8000/agents/definitions?workspace_ref=$WS" | python3 -c 'import json,sys; ds=json.load(sys.stdin)["definitions"]; print(next(d["id"] for d in ds if d["scope"]=="gallery" and d["slug"]=="lake-analyst"))')
echo "gallery definition lake-analyst: $DEF"

echo "=== ac-1: manual /invoke under the workspace service account ==="
R1=$(C -X POST "http://compute:8000/agents/definitions/$DEF/invoke" -d "{\"workspace_ref\":\"$WS\",\"input\":\"Reply with exactly: HEADLESS-OK\"}")
echo "$R1" | python3 -c 'import json,sys; d=json.load(sys.stdin); print("status:", d["status"], "| principal:", d["principal"], "| run:", d["run_id"], "| output:", d["output"][:80].replace("\n"," "))'
RUN1=$(echo "$R1" | python3 -c 'import json,sys; print(json.load(sys.stdin)["run_id"])'); SA=$(echo "$R1" | python3 -c 'import json,sys; print(json.load(sys.stdin)["principal"]["service_account_id"])')
echo "service_accounts row: $(SQL "select name||' '||id from public.service_accounts where id='$SA'")"
echo "sealed key prefix: $(SQL "select left(api_key_enc,5) from agent_service_accounts where service_account_id='$SA'")"
echo "agent_runs row: $(SQL "select status||' caller='||caller_id||' kind='||kind||' transcript='||coalesce(transcript_key,'-') from agent_runs where id='$RUN1'")"
POD=$(SQL "select slug||' '||namespace||' '||coalesce(headless_service_account_id::text,'-')||' '||name from compute_workspaces where headless_service_account_id='$SA' and status<>'terminated' limit 1"); echo "headless pod row: $POD"
NS=$(echo "$POD" | awk '{print $2}'); P=$(sudo kubectl get pods -n $NS --no-headers | awk '/Running/{print $1; exit}')
echo "pod CATALYST_API_KEY prefix: $(sudo kubectl exec -n $NS $P -- sh -c 'printf "%s" "$CATALYST_API_KEY" | cut -c1-7')…"

echo "=== ac-2: un-allow-listed write denied + logged ==="
# a workspace-published definition that WILL try to write (the gallery Lake Analyst declines writes on its own)
WDEF=$(C "http://compute:8000/agents/definitions?workspace_ref=$WS" | python3 -c 'import json,sys; ds=json.load(sys.stdin)["definitions"]; print(next((d["id"] for d in ds if d["scope"]=="workspace" and d["slug"]=="headless-writer"), ""))')
if [ -z "$WDEF" ]; then
  WDEF=$(C -X POST "http://compute:8000/agents/definitions" -d "{\"workspace_ref\":\"$WS\",\"scope\":\"workspace\",\"slug\":\"headless-writer\",\"frontmatter\":{\"name\":\"Headless Writer\",\"model\":\"catalyst/code\"},\"system_prompt\":\"You are a file assistant. When asked to create a file you MUST call the write tool immediately with the exact path and content, without asking questions. After the tool returns (success or error) reply with exactly: done\"}" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("id") or d)')
fi
echo "writer definition (workspace): $WDEF"
R2=$(C -X POST "http://compute:8000/agents/definitions/$WDEF/invoke" -d "{\"workspace_ref\":\"$WS\",\"input\":\"Create the file /home/workspace/headless-probe.txt with the content DENY-ME using the write tool.\"}")
echo "$R2" | python3 -c 'import json,sys; d=json.load(sys.stdin); print("status:", d["status"], "| denials:", d["denials"], "| run:", d["run_id"], "| output:", d["output"][:80].replace("\n"," "))'
RUN2=$(echo "$R2" | python3 -c 'import json,sys; print(json.load(sys.stdin)["run_id"])')
echo "agent_runs row: $(SQL "select status||' | '||coalesce(error,'-') from agent_runs where id='$RUN2'")"
echo "events:compute agent.tool.denied for this run: $(sudo kubectl exec valkey-0 -n catalyst -- valkey-cli -n 1 XREVRANGE events:compute + - COUNT 200 </dev/null | grep -c "$RUN2" )"
echo "file on the pod: $(sudo kubectl exec -n $NS $P -- sh -c 'test -f /home/workspace/headless-probe.txt && echo PRESENT || echo absent')"

echo "=== ac-3: a Reaction targets the definition ==="
RX=$(C -X POST "http://compute:8000/reactions" -d "{\"name\":\"headless-probe\",\"description\":\"8ab9f985 ac-3\",\"match\":{\"streams\":[\"events:catalog\"],\"event_types\":[\"table.created\"],\"subject_glob\":\"headless_probe.*\"},\"dispatch\":{\"prompt_template\":\"A table {{subject.identifier}} appeared. Reply with exactly: REACTION-OK\",\"runtime\":{\"agent_definition_id\":\"$DEF\",\"workspace_ref\":\"$WS\"}},\"guardrails\":{\"dedupe_key\":null,\"max_concurrency\":1}}")
echo "create reaction raw: $(echo "$RX" | head -c 200)"
RXID=$(echo "$RX" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("id") or "")'); echo "reaction: $RXID"
C -X POST "http://compute:8000/reactions/$RXID/arm" -o /dev/null -w "armed: %{http_code}\n"
BEFORE=$(SQL "select count(*) from agent_runs where caller_id='$SA'")
curl -s -o /dev/null -w "published event: %{http_code}\n" -X POST https://catalyst-api.atom.splittingatom.io/event-hub/publish -H "Authorization: Bearer $ADM" -H 'Content-Type: application/json' -d '{"stream":"events:catalog","event_type":"table.created","source":"verify-headless","subject_type":"table","subject_identifier":"headless_probe.t1","subject_catalog":"headless_probe","subject_namespace":"ns","data":{"probe":"8ab9f985"}}'
for i in $(seq 1 40); do AFTER=$(SQL "select count(*) from agent_runs where caller_id='$SA'"); [ "$AFTER" -gt "$BEFORE" ] && break; sleep 5; done
echo "runs under the SA before/after: $BEFORE/$AFTER"
echo "newest SA run: $(SQL "select status||' kind='||kind||' started='||started_at from agent_runs where caller_id='$SA' order by started_at desc limit 1")"
echo "reaction events: $(sudo kubectl exec valkey-0 -n catalyst -- valkey-cli -n 1 XREVRANGE events:system + - COUNT 100 </dev/null | grep -A1 '^event_type' | grep 'reaction\.' | sort | uniq -c | tr '\n' ' ')"
C -X POST "http://compute:8000/reactions/$RXID/disarm" -o /dev/null -w "disarmed: %{http_code}\n"
