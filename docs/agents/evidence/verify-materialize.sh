#!/bin/bash
# Runs ON compute1. 45224610 ac-1..3 on claude's pod through the BFF. $1 = admin JWT, $2 = claude JWT.
set -u
ADM="$1"; CLA="$2"; BFF=https://foundry.atom.splittingatom.io/bff; CT='Content-Type: application/json'
ID=3dc2bf53-689f-4878-bb4e-5a402c6938db; NS=catalyst-ws-a54d7c34ea; DEP=ws-a54d7c34ea; K="sudo kubectl exec -n catalyst deploy/api --"
kinds() { grep '^event:' "$1" | cut -d' ' -f2 | grep -v thinking | uniq | tr '\n' ' '; }
q() { sudo kubectl exec -i supabase-db-0 -n catalyst -- psql -U supabase -d supabase -At -c "set search_path to compute,public; $1" </dev/null | tail -1; }
stop_pod() { $K curl -s -o /dev/null -X POST http://compute:8000/workspaces/$ID/stop -H "Authorization: Bearer $CLA" </dev/null; for i in $(seq 1 40); do [ "$(q "select status from compute_workspaces where id='$ID'")" = "stopped" ] && break; sleep 3; done; echo "pod: $(q "select status from compute_workspaces where id='$ID'")"; }
newsess() { curl -s -X POST $BFF/agents/$ID/sessions -H "Authorization: Bearer $CLA" -H "$CT" -d '{}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])'; }
last_mat() { sudo kubectl exec valkey-0 -n catalyst -- valkey-cli -n 1 XREVRANGE events:compute + - COUNT 40 </dev/null | grep -A12 '^agent.runtime.materialized' | grep '^{"workspace_id' | head -1; }
pv() { sudo kubectl exec -n $NS deploy/$DEP -- sh -c 'cd /home/workspace/.pi 2>/dev/null && { echo "agents: $(ls agents 2>/dev/null | tr "\n" " ")"; echo "manifest: $(cat agents/.materialized.json 2>/dev/null | tr -d "\n ")"; echo "settings.json: $(cat settings.json 2>/dev/null | tr -d "\n ")"; stat -c "%n %Y" agents/*.md settings.json 2>/dev/null | tr "\n" ";"; echo; } || echo "no .pi dir"' </dev/null 2>/dev/null; }
echo "=== prep: effective set for claude in foundry-demo (from the record) ==="
curl -s "$BFF/agents/definitions?workspace_ref=foundry-demo" -H "Authorization: Bearer $CLA" | python3 -c 'import json,sys; ds=json.load(sys.stdin)["definitions"]; print(sorted(set((d["slug"],d["scope"]) for d in ds)))'
echo "claude user-global settings: $(curl -s "$BFF/agents/settings/effective?workspace_ref=foundry-demo" -H "Authorization: Bearer $CLA" | python3 -c 'import json,sys; e=json.load(sys.stdin); print({k:(v["value"],v["source"]) for k,v in e.get("effective",e).items() if isinstance(v,dict) and "source" in v})')"
echo "=== ac-1: stop, DELETE the PVC, wake via a turn → fresh PV holds agents + settings; one names-only event ==="
stop_pod
sudo kubectl delete pvc --all -n $NS --wait=true --timeout=120s 2>&1 | tail -1; echo "pvcs now: $(sudo kubectl get pvc -n $NS --no-headers 2>/dev/null | wc -l)"
S1=$(newsess); curl -s -N -m 400 -X POST $BFF/agents/$ID/sessions/$S1/turns -H "Authorization: Bearer $CLA" -H "$CT" -d '{"message":"Reply with the single word ready."}' > /tmp/mat1.sse
echo "turn1: $(kinds /tmp/mat1.sse) | pod image: $(sudo kubectl get pods -n $NS -o jsonpath='{.items[0].spec.containers[0].image}' | sed 's#.*/##')"
echo "PV after wake:"; pv
EV1=$(last_mat); echo "event: $EV1"
echo "event has values? $(echo "$EV1" | python3 -c 'import json,sys; d=json.load(sys.stdin); print("NO" if not any(k in d for k in ("content","system_prompt","default_model_value")) and "catalyst/" not in json.dumps(d) else "YES")')"
echo "compute log: $(sudo kubectl logs -n catalyst deploy/compute --since=10m 2>/dev/null | grep 'materialized agent pod' | tail -1 | cut -c1-200)"
echo "=== ac-2: reserved registry still rejects CATALYST_* / gateway keys from admin env tiers ==="
for KEY in CATALYST_MCP_URL CATALYST_API_KEY CATALYST_FOUNDRY_API_URL OPENAI_API_KEY ANTHROPIC_BASE_URL; do
  printf '%s -> ' $KEY; curl -s -w ' %{http_code}' -X POST $BFF/env -H "Authorization: Bearer $ADM" -H "$CT" -d "{\"scope_level\":\"platform\",\"key\":\"$KEY\",\"type\":\"plain\",\"value\":\"x\"}" | cut -c1-110; echo
done
printf 'control (allowed key) -> '; R=$(curl -s -w ' %{http_code}' -X POST $BFF/env -H "Authorization: Bearer $ADM" -H "$CT" -d '{"scope_level":"platform","key":"MATERIALIZE_PROBE","type":"plain","value":"1"}'); echo "$R" | tail -c 4; EID=$(echo "$R" | python3 -c 'import sys,json; print(json.loads(sys.stdin.read().rsplit(" ",1)[0])["id"])' 2>/dev/null); [ -n "$EID" ] && curl -s -o /dev/null -w "cleanup delete: %{http_code}\n" -X DELETE $BFF/env/$EID -H "Authorization: Bearer $ADM"
echo "=== ac-3: idempotent — stop (PVC kept) and wake again: nothing written, files untouched ==="
BEFORE=$(pv | tail -1); stop_pod
S2=$(newsess); curl -s -N -m 400 -X POST $BFF/agents/$ID/sessions/$S2/turns -H "Authorization: Bearer $CLA" -H "$CT" -d '{"message":"Reply with the single word again."}' > /tmp/mat2.sse
echo "turn2: $(kinds /tmp/mat2.sse)"; AFTER=$(pv | tail -1)
echo "mtimes unchanged: $([ "$BEFORE" = "$AFTER" ] && echo yes || echo NO)"; echo "event: $(last_mat)"
echo "materialized events for this pod in the last 40: $(sudo kubectl exec valkey-0 -n catalyst -- valkey-cli -n 1 XREVRANGE events:compute + - COUNT 40 </dev/null | grep -c '^agent.runtime.materialized')"
echo "=== extra: a turn on the already-running pod does not re-materialize ==="
N0=$(sudo kubectl logs -n $NS deploy/$DEP 2>/dev/null | grep -c 'materialized ')
curl -s -N -m 300 -X POST $BFF/agents/$ID/sessions/$S2/turns -H "Authorization: Bearer $CLA" -H "$CT" -d '{"message":"Reply with the single word third."}' > /tmp/mat3.sse
echo "turn3: $(kinds /tmp/mat3.sse) | adapter materialize log lines before/after: $N0/$(sudo kubectl logs -n $NS deploy/$DEP 2>/dev/null | grep -c 'materialized ')"
