#!/bin/bash
set -euo pipefail

mkdir -p /run/sshd
if [[ -n "${WORKSPACE_SSH_PASSWORD:-}" ]]; then
    echo "workspace:${WORKSPACE_SSH_PASSWORD}" | chpasswd
    sed -i 's/^PasswordAuthentication.*/PasswordAuthentication yes/' /etc/ssh/sshd_config
fi
/usr/sbin/sshd

echo 'export PATH="/opt/claude-code:$PATH"' >> /home/workspace/.bashrc

exec gosu workspace bash -lc 'ttyd --port 7681 --writable bash -lc "claude"'
