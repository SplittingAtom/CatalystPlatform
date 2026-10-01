#!/bin/bash
# Entrypoint for the catalyst-agent-pi Runtime: start the foundry-agent-adapter
# as the unprivileged `workspace` user. The adapter renders Pi's config from the
# injected env at startup and spawns `pi --mode rpc` on demand.
#
# No sshd, no ttyd, no ingress: the pod is reachable only through the compute
# invocation path (ClusterIP service → this port).
set -euo pipefail

PORT="${CATALYST_EDITOR_PORT:-8099}"
AGENT_DIR="${PI_CODING_AGENT_DIR:-/opt/pi/agent}"
WORKSPACE_DIR="${FOUNDRY_WORKSPACE_DIR:-/home/workspace}"
SESSION_DIR="${PI_CODING_AGENT_SESSION_DIR:-${WORKSPACE_DIR}/.pi/sessions}"

# The PVC is mounted over /home/workspace at runtime; make the Pi dirs on it
# (and the ephemeral agent dir) writable by the workspace user.
mkdir -p "${AGENT_DIR}" "${SESSION_DIR}"
chown -R workspace:workspace "${AGENT_DIR}" "${WORKSPACE_DIR}/.pi"
cd "${WORKSPACE_DIR}"

# Fail fast (-> CrashLoopBackOff, surfaced by the platform) if Pi is not
# resolvable for the workspace user — never serve an adapter with no agent.
if ! gosu workspace bash -lc 'command -v pi' >/dev/null 2>&1; then
    echo "FATAL: pi not resolvable on the workspace user's PATH" >&2
    exit 1
fi

echo "catalyst-agent-pi: starting foundry-agent-adapter on 0.0.0.0:${PORT}"
exec gosu workspace env HOME="${WORKSPACE_DIR}" \
    uvicorn foundry_agent_adapter.main:app --host 0.0.0.0 --port "${PORT}" \
        --app-dir /opt/foundry-agent-adapter --no-access-log
