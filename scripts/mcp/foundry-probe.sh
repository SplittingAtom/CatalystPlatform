#!/usr/bin/env bash
# foundry-probe.sh - run foundry_probe.py inside the api pod via compute1.
#
# Usage:  scripts/mcp/foundry-probe.sh [probe args...]
#   scripts/mcp/foundry-probe.sh tools
#   scripts/mcp/foundry-probe.sh --protocol 2026-07-28 call list_runtimes '{}'
#   scripts/mcp/foundry-probe.sh assert-redacted list_runtimes '{}' --ignore-key tokens_used
#   scripts/mcp/foundry-probe.sh suite ./my-suite.json     # local file is shipped via env
#   scripts/mcp/foundry-probe.sh --selftest                # runs locally, no ssh/cluster
# Run `... --help` style usage via: python3 scripts/mcp/foundry_probe.py --help
#
# Environment (forwarded to the pod only when set):
#   FOUNDRY_MCP_URL  FOUNDRY_LOGIN_EMAIL  FOUNDRY_LOGIN_PASSWORD  FOUNDRY_API_KEY
#   FOUNDRY_PROBE_HOST  ssh target (default claude@compute1.atom.splittingatom.io)
#
# WARNING: credentials are passed as `env VAR=value` on the remote command line, so they are
# visible in the local and remote `ps` output and may land in the remote shell/audit history.
# Use throwaway keys / test accounts and rotate or revoke them afterwards.
#
# Exit code is the probe's: 0 ok | 1 check failed | 2 redaction leak | 3 usage/transport error.
set -euo pipefail

HOST="${FOUNDRY_PROBE_HOST:-claude@compute1.atom.splittingatom.io}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROBE="$HERE/foundry_probe.py"
REMOTE_PY="/tmp/foundry_probe.py"

if [[ "${1:-}" == "--selftest" ]]; then
  exec python3 "$PROBE" --selftest
fi

args=("$@")
env_pairs=()

# `suite <local file>`: the script owns the pod's stdin, so ship the JSON through an env var.
for ((i = 0; i + 1 < ${#args[@]}; i++)); do
  if [[ "${args[i]}" == "suite" && -f "${args[i+1]}" ]]; then
    env_pairs+=("FOUNDRY_SUITE_JSON=$(cat "${args[i+1]}")")
    args[i+1]="env:FOUNDRY_SUITE_JSON"
    break
  fi
done

for var in FOUNDRY_MCP_URL FOUNDRY_LOGIN_EMAIL FOUNDRY_LOGIN_PASSWORD FOUNDRY_API_KEY; do
  if [[ -n "${!var:-}" ]]; then
    env_pairs+=("$var=${!var}")
  fi
done

scp -q "$PROBE" "$HOST:$REMOTE_PY"

# printf %q quotes every word for the remote shell; `python3 -` reads the script from stdin,
# so probe args follow the `-` positionally.
remote_cmd="$(printf '%q ' sudo kubectl exec -i -n catalyst deploy/api -- \
  env ${env_pairs[@]+"${env_pairs[@]}"} python3 - ${args[@]+"${args[@]}"})"

exec ssh -n "$HOST" "${remote_cmd}< $REMOTE_PY"
