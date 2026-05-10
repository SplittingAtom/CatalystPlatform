#!/bin/bash
set -euo pipefail

mkdir -p /run/sshd
if [[ -n "${WORKSPACE_SSH_PASSWORD:-}" ]]; then
    echo "workspace:${WORKSPACE_SSH_PASSWORD}" | chpasswd
    sed -i 's/^PasswordAuthentication.*/PasswordAuthentication yes/' /etc/ssh/sshd_config
fi
/usr/sbin/sshd

mkdir -p /home/workspace/.langflow
chown -R workspace:workspace /home/workspace/.langflow

exec gosu workspace python3 -m langflow run --host 0.0.0.0 --port 7860
