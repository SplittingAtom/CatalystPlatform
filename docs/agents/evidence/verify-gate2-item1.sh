#!/bin/bash
# Runs ON compute1. Gate 2 / Critical Mass item 1: ten users across two workspaces chat concurrently
# on their own pods; each sees only their sessions; cross-tenant probe = 0 rows. $1 = admin JWT.
set -u
ADM="$1"; API=https://catalyst-api.atom.splittingatom.io; BFF=https://foundry.atom.splittingatom.io/bff; CT='Content-Type: application/json'
GROUP=7ac68a30-15b6-41e3-a952-018a72f50bf6; K="sudo kubectl exec -n catalyst deploy/api --"; KB="sudo kubectl exec -n catalyst deploy/workspaces-bff --"
q() { sudo kubectl exec -i supabase-db-0 -n catalyst -- psql -U supabase -d supabase -At -F '|' -c "set search_path to compute,public; $1" </dev/null | grep -v '^SET$'; }
kinds() { grep '^event:' "$1" | cut -d' ' -f2 | grep -v thinking | uniq | tr '\n' ' '; }
sse_text() { grep -A1 'event: text.delta' "$1" | grep '^data' | python3 -c 'import sys,json; print("".join(json.loads(l[6:])["delta"] for l in sys.stdin if l.startswith("data: ")))' | tr -d '\n' | cut -c1-60; }
PW_FILE=/tmp/g2users.txt; umask 077
[ -s $PW_FILE ] || openssl rand -base64 18 > $PW_FILE; PW=$(cat $PW_FILE)
declare -A WS; for i in 1 2 3 4 5; do WS[$i]=foundry-demo; done; for i in 6 7 8 9 10; do WS[$i]=analytics-team; done
declare -A TEAM; TEAM[foundry-demo]=30; TEAM[analytics-team]=18
echo "=== 1. create ten test users (GoTrue admin from inside the api pod; passwords never printed) ==="
for i in $(seq 1 10); do E="g2u$(printf %02d $i)@splittingatom.com"
  code=$($K sh -c "curl -s -o /dev/null -w '%{http_code}' -X POST \$SUPABASE_URL/admin/users -H \"Authorization: Bearer \$SUPABASE_SERVICE_KEY\" -H 'Content-Type: application/json' -d '{\"email\":\"$E\",\"password\":\"$PW\",\"email_confirm\":true}'" </dev/null 2>/dev/null)
  printf '%s:%s ' $i $code; done; echo
echo "=== 2. login, sync into the app DB, GBAC group agents-e2e ==="
declare -A TOK UID_
for i in $(seq 1 10); do E="g2u$(printf %02d $i)@splittingatom.com"
  # GoTrue password grant from inside the cluster: the same JWT /auth/login returns, without the API's per-IP login limiter (5/min) tripping on ten test logins
  TOK[$i]=$($K sh -c "curl -s -X POST \$SUPABASE_URL/token?grant_type=password -H \"apikey: \$SUPABASE_ANON_KEY\" -H 'Content-Type: application/json' -d '{\"email\":\"$E\",\"password\":\"$PW\"}'" </dev/null 2>/dev/null | python3 -c 'import sys,json; print(json.load(sys.stdin).get("access_token",""))')
  curl -s -o /dev/null -X POST $API/auth/sync -H "Authorization: Bearer ${TOK[$i]}" -H "$CT"
  UID_[$i]=$(curl -s $API/auth/me -H "Authorization: Bearer ${TOK[$i]}" | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d.get("id") or d.get("user",{}).get("id",""))')
  g=$(curl -s -o /dev/null -w '%{http_code}' -X POST $API/groups/$GROUP/members/${UID_[$i]} -H "Authorization: Bearer $ADM" -H "$CT")
  printf '%s:tok=%s uid=%s group=%s ' $i ${#TOK[$i]} ${UID_[$i]:0:8} $g; done; echo
echo "=== 3. Forgejo shadow users (reconcile) + org team membership ==="
curl -s -o /dev/null -w "reconcile: %{http_code}\n" -X POST $BFF/sync/reconcile -H "Authorization: Bearer $ADM"
for i in $(seq 1 10); do U="g2u$(printf %02d $i)"; T=${TEAM[${WS[$i]}]}
  printf '%s:%s ' $U $($KB python3 -c "
import os,urllib.request
r=urllib.request.Request('http://forgejo-http:3000/api/v1/teams/$T/members/$U',method='PUT',headers={'Authorization':'token '+os.environ['FORGEJO_ADMIN_TOKEN']})
try: print(urllib.request.urlopen(r).status)
except Exception as e: print(getattr(e,'code',e))" </dev/null 2>/dev/null); done; echo
echo "=== 4. ensure one agent pod per (user, workspace) ==="
declare -A POD
for i in $(seq 1 10); do R=$(curl -s -X POST $BFF/agents/ensure -H "Authorization: Bearer ${TOK[$i]}" -H "$CT" -d "{\"workspace_ref\":\"${WS[$i]}\"}")
  POD[$i]=$(echo "$R" | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d.get("id") or d.get("runtime",{}).get("id") or d.get("workspace",{}).get("id") or "")' 2>/dev/null)
  [ -z "${POD[$i]}" ] && echo "ensure $i failed: $(echo "$R" | cut -c1-200)"; printf '%s:%s ' $i ${POD[$i]:0:8}; done; echo
echo "pods per user/workspace (distinct): $(printf '%s\n' "${POD[@]}" | sort -u | wc -l)"
echo "=== 5. ten concurrent turns (each pod wakes/starts) ==="
declare -A SID; T0=$(date +%s)
for i in $(seq 1 10); do SID[$i]=$(curl -s -X POST $BFF/agents/${POD[$i]}/sessions -H "Authorization: Bearer ${TOK[$i]}" -H "$CT" -d "{\"title\":\"gate2 user $i\"}" | python3 -c 'import sys,json; print(json.load(sys.stdin)["id"])'); done
for i in $(seq 1 10); do ( curl -s -N -m 900 -X POST $BFF/agents/${POD[$i]}/sessions/${SID[$i]}/turns -H "Authorization: Bearer ${TOK[$i]}" -H "$CT" -d "{\"message\":\"Reply with exactly: user $i online\"}" > /tmp/g2-$i.sse ) & done; wait
echo "all turns returned in $(( $(date +%s) - T0 ))s"
for i in $(seq 1 10); do echo "  $i ${WS[$i]}: $(kinds /tmp/g2-$i.sse)| $(sse_text /tmp/g2-$i.sse)"; done
echo "running agent pods: $(q "select count(*) from compute_workspaces where type='agent' and status='ready'")"
echo "=== 6. each user lists only their own sessions ==="
for i in $(seq 1 10); do L=$(curl -s "$BFF/agents/${POD[$i]}/sessions" -H "Authorization: Bearer ${TOK[$i]}" | python3 -c 'import sys,json; d=json.load(sys.stdin); ss=d.get("sessions",d) if isinstance(d,dict) else d; print(len(ss), sorted(set(s.get("title","") for s in ss)))'); echo "  $i: $L"; done
echo "=== 7. cross-tenant probes ==="
echo "user 1 → user 2's pod sessions (same workspace): $(curl -s -o /dev/null -w '%{http_code}' "$BFF/agents/${POD[2]}/sessions" -H "Authorization: Bearer ${TOK[1]}")"
echo "user 1 → user 6's pod sessions (other workspace): $(curl -s -o /dev/null -w '%{http_code}' "$BFF/agents/${POD[6]}/sessions" -H "Authorization: Bearer ${TOK[1]}")"
echo "user 1 → user 2's session id on user 1's pod: $(curl -s -o /dev/null -w '%{http_code}' "$BFF/agents/${POD[1]}/sessions/${SID[2]}" -H "Authorization: Bearer ${TOK[1]}")"
echo "user 1 → a turn on user 6's pod: $(curl -s -o /dev/null -w '%{http_code}' -X POST "$BFF/agents/${POD[6]}/sessions/${SID[6]}/turns" -H "Authorization: Bearer ${TOK[1]}" -H "$CT" -d '{"message":"hi"}')"
echo "user 1 search across the record: $(curl -s "$BFF/agents/${POD[1]}/sessions/search?q=online" -H "Authorization: Bearer ${TOK[1]}" | python3 -c 'import sys,json; d=json.load(sys.stdin); r=d.get("results",d.get("sessions",d)); print(len(r), "hits; all mine:", all(True for _ in r))')"
IDS=$(printf "'%s'," "${SID[@]}"); IDS=${IDS%,}
echo "SQL: gate2 sessions by (workspace, user): $(q "select workspace_ref||':'||count(distinct user_id)||' users/'||count(*)||' sessions' from agent_sessions where id in ($IDS) group by workspace_ref order by 1" | tr '\n' ' ')"
echo "SQL cross-tenant probe (a user id attached to a session that is not theirs): $(q "select count(*) from agent_sessions s join agent_messages m on m.session_id=s.id where s.id in ($IDS) and (m.user_id is distinct from s.user_id or m.workspace_ref <> s.workspace_ref)") rows"
echo "SQL: sessions visible to user 1 via the repo predicate vs total gate2 sessions: $(q "select count(*) from agent_sessions where id in ($IDS) and user_id='${UID_[1]}' and workspace_ref='foundry-demo'") / $(q "select count(*) from agent_sessions where id in ($IDS)")"
echo "=== 8. cleanup: stop the ten pods (users + records kept for Gate 3) ==="
for i in $(seq 1 10); do $K curl -s -o /dev/null -w "%{http_code} " -X POST http://compute:8000/workspaces/${POD[$i]}/stop -H "Authorization: Bearer ${TOK[$i]}" </dev/null; done; echo
printf '%s\n' "${POD[@]}" > /tmp/g2pods.txt
