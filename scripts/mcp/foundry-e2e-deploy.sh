#!/usr/bin/env bash
# Run the Foundry MCP deploy end-to-end (scripts/mcp/foundry_e2e_deploy.py) inside the
# cluster, as the AI test account, then delete the Forgejo org + repo it created.
#
#   scripts/mcp/foundry-e2e-deploy.sh                 # full run + cleanup
#   E2E_KEEP=1 scripts/mcp/foundry-e2e-deploy.sh      # keep the Runtime and the org/repo
#   E2E_SUFFIX=... FOUNDRY_LOGIN_EMAIL=... FOUNDRY_LOGIN_PASSWORD=... (override the defaults)
#
# The scripts are shipped over kubectl exec stdin as a tar (no rsync needed), so
# they run from the working tree. Exit code is the test's (0 pass, 1 fail, 3 transport).
set -uo pipefail

HOST=${COMPUTE1_SSH:-claude@compute1.atom.splittingatom.io}
DIR=$(cd "$(dirname "$0")" && pwd)
SUFFIX=${E2E_SUFFIX:-$(date -u +%d%H%M%S)}
EMAIL=${FOUNDRY_LOGIN_EMAIL:-claude@splittingatom.com}
PASSWORD=${FOUNDRY_LOGIN_PASSWORD:-${CATALYST_TEST_PASSWORD:?set FOUNDRY_LOGIN_PASSWORD or CATALYST_TEST_PASSWORD}}
KEEP=${E2E_KEEP:-0}
OUT=${E2E_OUT:-/tmp/foundry-e2e-deploy-$SUFFIX.log}

ENVS="E2E_SUFFIX=$SUFFIX FOUNDRY_LOGIN_EMAIL=$EMAIL FOUNDRY_LOGIN_PASSWORD=$PASSWORD E2E_KEEP=$KEEP"
for v in E2E_CONTAINER E2E_READY_TIMEOUT E2E_SERVE_TIMEOUT FOUNDRY_MCP_URL; do
  [ -n "${!v:-}" ] && ENVS="$ENVS $v=${!v}"
done

echo "== foundry deploy e2e: suffix $SUFFIX as $EMAIL (log $OUT)"
tar -C "$DIR" -cf - foundry_mcp_client.py foundry_e2e_deploy.py \
  | ssh "$HOST" "sudo kubectl exec -i -n catalyst deploy/api -- sh -c 'rm -rf /tmp/fe2e && mkdir -p /tmp/fe2e && tar -xf - -C /tmp/fe2e && env $ENVS python3 /tmp/fe2e/foundry_e2e_deploy.py'" \
  | tee "$OUT"
RC=${PIPESTATUS[1]}

if [ "$KEEP" != "1" ]; then
  WS=$(grep '^SUMMARY ' "$OUT" | tail -1 | sed 's/^SUMMARY //' | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d["workspace"], d["project"])' 2>/dev/null || true)
  if [ -n "$WS" ]; then
    echo "== forgejo cleanup: $WS"
    tar -C "$DIR" -cf - foundry_e2e_cleanup.py \
      | ssh "$HOST" "sudo kubectl exec -i -n catalyst deploy/workspaces-bff -- sh -c 'mkdir -p /tmp/fe2e && tar -xf - -C /tmp/fe2e && python3 /tmp/fe2e/foundry_e2e_cleanup.py $WS'"
  fi
fi
echo "== exit $RC"
exit "$RC"
