#!/bin/bash
set -euo pipefail

mkdir -p /run/sshd
if [[ -n "${WORKSPACE_SSH_PASSWORD:-}" ]]; then
    echo "workspace:${WORKSPACE_SSH_PASSWORD}" | chpasswd
    sed -i 's/^PasswordAuthentication.*/PasswordAuthentication yes/' /etc/ssh/sshd_config
fi
/usr/sbin/sshd

if [[ -n "${WORKSPACE_ACCESS_TOKEN:-}" ]]; then
    export PASSWORD="${WORKSPACE_ACCESS_TOKEN}"
    exec gosu workspace code-server --bind-addr=0.0.0.0:8080 --auth=password /home/workspace
else
    exec gosu workspace code-server --bind-addr=0.0.0.0:8080 --auth=none /home/workspace
fi
