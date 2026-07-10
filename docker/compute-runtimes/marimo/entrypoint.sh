#!/bin/bash
set -euo pipefail

mkdir -p /run/sshd
if [[ -n "${WORKSPACE_SSH_PASSWORD:-}" ]]; then
    echo "workspace:${WORKSPACE_SSH_PASSWORD}" | chpasswd
    sed -i 's/^PasswordAuthentication.*/PasswordAuthentication yes/' /etc/ssh/sshd_config
fi
/usr/sbin/sshd

TOKEN="${WORKSPACE_ACCESS_TOKEN:-}"
if [[ -n "${TOKEN}" ]]; then
    exec gosu workspace marimo edit \
        --host 0.0.0.0 --port 2718 --headless \
        --token-password "${TOKEN}" /home/workspace
else
    exec gosu workspace marimo edit \
        --host 0.0.0.0 --port 2718 --headless --no-token /home/workspace
fi
