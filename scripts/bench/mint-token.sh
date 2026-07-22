#!/usr/bin/env bash
# Mint a GoTrue JWT for the bench user via the API /auth/login proxy.
# Credentials come from env (BENCH_EMAIL/BENCH_PASSWORD) or scripts/bench/.env
# (gitignored). The token is written to the path in $1 (default: a private temp
# file) with 0600 perms and is NEVER printed to stdout.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
[ -f "$HERE/.env" ] && set -a && . "$HERE/.env" && set +a
. "$HERE/config.sh"

OUT="${1:-${TMPDIR:-/tmp}/.catalyst_bench_jwt}"

if [ -z "${BENCH_EMAIL:-}" ] || [ -z "${BENCH_PASSWORD:-}" ]; then
  echo "ERROR: set BENCH_EMAIL and BENCH_PASSWORD (env or scripts/bench/.env)" >&2
  exit 2
fi

resp="$(curl -s -w '\n%{http_code}' --max-time 20 -X POST "$API_HOST/auth/login" \
  -H 'Content-Type: application/json' \
  -d "{\"email\":\"$BENCH_EMAIL\",\"password\":\"$BENCH_PASSWORD\"}")"
code="$(printf '%s' "$resp" | tail -1)"
body="$(printf '%s' "$resp" | sed '$d')"

if [ "$code" != "200" ]; then
  echo "ERROR: login failed (HTTP $code)" >&2
  exit 1
fi

printf '%s' "$body" | jq -r '.access_token // .token // .session.access_token // empty' > "$OUT"
tok="$(cat "$OUT")"
if [ -z "$tok" ]; then echo "ERROR: no access_token in login response" >&2; exit 1; fi
chmod 600 "$OUT"
echo "token minted -> $OUT (len=${#tok})"
