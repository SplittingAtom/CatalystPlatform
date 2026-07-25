#!/bin/bash
# Shared entrypoint for ALL opencode Container definitions. The mode is
# selected from the injected CATALYST_RUNTIME slug; OPENCODE_MODE overrides it
# for local testing.
#
#   web   → opencode serve --hostname 0.0.0.0 --port $CATALYST_EDITOR_PORT
#   tui   → opencode TUI wrapped in ttyd on $CATALYST_EDITOR_PORT (like claude-code)
#   agent → HEADLESS run-to-completion (opencode-p1, spec 0caa3c5e): runs the
#           injected CATALYST_AGENT_PROMPT non-interactively to completion, no
#           TUI, no serve, no ingress, no server password. Delegates to
#           agent-run.sh and exits with a meaningful status code.
#
# For web/tui the app must listen on CATALYST_EDITOR_PORT (= the definition's
# app_port) — the provisioner's TCP readiness probe gates "ready" on it. The
# agent mode has NO server and NO readiness probe (it runs as a k8s Job).
set -euo pipefail

# --- mode + port resolution ---
PORT="${CATALYST_EDITOR_PORT:-4096}"
MODE="tui"
case "${CATALYST_RUNTIME:-}" in
    *agent) MODE="agent" ;;
    *web) MODE="web" ;;
    *tui) MODE="tui" ;;
esac
MODE="${OPENCODE_MODE:-$MODE}"

cd /home/workspace

# --- Headless agent: no sshd, no server, run the prompt and exit ---
if [[ "$MODE" == "agent" ]]; then
    exec /opt/opencode/agent-run.sh
fi

# --- sshd for interactive modes (key-only unless a password was injected) ---
mkdir -p /run/sshd
if [[ -n "${WORKSPACE_SSH_PASSWORD:-}" ]]; then
    echo "workspace:${WORKSPACE_SSH_PASSWORD}" | chpasswd
    sed -i 's/^PasswordAuthentication.*/PasswordAuthentication yes/' /etc/ssh/sshd_config
fi
/usr/sbin/sshd

# Fail fast (-> CrashLoopBackOff, surfaced by the platform) instead of
# serving a terminal/server whose inner command cannot start.
if ! gosu workspace bash -lc 'command -v opencode' >/dev/null 2>&1; then
    echo "FATAL: opencode not resolvable on the login-shell PATH" >&2
    exit 1
fi

if [[ "$MODE" == "web" ]]; then
    # Web serve. A per-instance password protects the HTTP server; fall back
    # to the bootstrap access token, else run open (dev only).
    export OPENCODE_SERVER_PASSWORD="${OPENCODE_SERVER_PASSWORD:-${WORKSPACE_ACCESS_TOKEN:-}}"
    echo "opencode: starting web server on 0.0.0.0:${PORT}"
    exec gosu workspace bash -lc "opencode serve --hostname 0.0.0.0 --port ${PORT}"
else
    # TUI over the compute WebSocket terminal (ttyd), mirroring claude-code.
    echo "opencode: starting TUI over ttyd on 0.0.0.0:${PORT}"
    exec gosu workspace bash -lc "ttyd --port ${PORT} --interface 0.0.0.0 --writable bash -lc 'cd /home/workspace && exec opencode'"
fi
