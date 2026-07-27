#!/bin/bash
set -euo pipefail

mkdir -p /run/sshd
if [[ -n "${WORKSPACE_SSH_PASSWORD:-}" ]]; then
    echo "workspace:${WORKSPACE_SSH_PASSWORD}" | chpasswd
    sed -i 's/^PasswordAuthentication.*/PasswordAuthentication yes/' /etc/ssh/sshd_config
fi
/usr/sbin/sshd

# Fail fast (-> CrashLoopBackOff, which the platform surfaces) instead of
# serving a terminal whose inner command cannot start.
if ! gosu workspace bash -lc 'command -v claude' >/dev/null 2>&1; then
    echo "FATAL: claude CLI not resolvable on the login-shell PATH" >&2
    exit 1
fi

PORT="${CATALYST_EDITOR_PORT:-7681}"
echo "claude-code runtime: ttyd on :${PORT} ($(gosu workspace bash -lc 'claude --version' 2>/dev/null || echo 'version unknown'))"

exec gosu workspace bash -lc "ttyd --port ${PORT} --writable bash -lc claude"
