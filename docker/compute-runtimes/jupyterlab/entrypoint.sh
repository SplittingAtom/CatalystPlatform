#!/bin/bash
set -euo pipefail

# --- SSH setup (inlined to keep image build context self-contained) ---
mkdir -p /run/sshd
if [[ -n "${WORKSPACE_SSH_PASSWORD:-}" ]]; then
    echo "workspace:${WORKSPACE_SSH_PASSWORD}" | chpasswd
    sed -i 's/^PasswordAuthentication.*/PasswordAuthentication yes/' /etc/ssh/sshd_config
fi
/usr/sbin/sshd

# --- JupyterLab ---
TOKEN="${WORKSPACE_ACCESS_TOKEN:-}"
exec gosu workspace jupyter lab \
    --ip=0.0.0.0 --port=8888 --no-browser \
    --ServerApp.token="${TOKEN}" --ServerApp.password=''
