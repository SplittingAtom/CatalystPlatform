#!/bin/bash
# Enable the Workspaces + Compute admin feature flags after deploy.
#
# Run from your dev machine (or anywhere that can reach the API).
# Prompts for admin credentials; logs in; toggles both flags.

set -euo pipefail

API_URL="${CATALYST_API_URL:-https://catalyst-api.atom.splittingatom.io}"
ADMIN_EMAIL="${CATALYST_ADMIN_EMAIL:-admin@splittingatom.com}"

echo "API:   $API_URL"
echo "User:  $ADMIN_EMAIL"

if [[ -z "${CATALYST_ADMIN_PASSWORD:-}" ]]; then
  read -rsp "Admin password: " ADMIN_PASSWORD
  echo
else
  ADMIN_PASSWORD="$CATALYST_ADMIN_PASSWORD"
fi

echo ""
echo "==> Logging in…"
LOGIN=$(curl -sk -X POST "$API_URL/auth/login" \
  -H "Content-Type: application/json" \
  -d "{\"email\":\"$ADMIN_EMAIL\",\"password\":\"$ADMIN_PASSWORD\"}")

TOKEN=$(echo "$LOGIN" | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d.get("access_token") or d.get("token") or "")')

if [[ -z "$TOKEN" ]]; then
  echo "FATAL: login failed."
  echo "$LOGIN"
  exit 1
fi

toggle_flag() {
  local flag="$1"
  local state
  state=$(curl -sk -H "Authorization: Bearer $TOKEN" \
    "$API_URL/config/v2/flags/$flag" \
    | python3 -c 'import sys,json
try:
  d=json.load(sys.stdin)
  print("enabled" if d.get("enabled") else "disabled")
except Exception:
  print("missing")')

  if [[ "$state" == "enabled" ]]; then
    echo "  $flag: already enabled"
    return
  fi
  if [[ "$state" == "missing" ]]; then
    echo "  $flag: flag not found (migration didn't run?). Skipping."
    return
  fi

  curl -sk -X POST "$API_URL/config/v2/flags/$flag/toggle" \
    -H "Authorization: Bearer $TOKEN" > /dev/null
  echo "  $flag: enabled"
}

echo ""
echo "==> Toggling feature flags…"
toggle_flag workspaces_enabled
toggle_flag compute_admin_enabled

echo ""
echo "==> Verifying workspace module health…"
curl -sk -H "Authorization: Bearer $TOKEN" "$API_URL/workspaces/health" | python3 -m json.tool

echo ""
echo "Done. Log in at https://catalyst.atom.splittingatom.io and look for the"
echo "Workspaces tab. Admins also get a Compute entry in the user dropdown."
