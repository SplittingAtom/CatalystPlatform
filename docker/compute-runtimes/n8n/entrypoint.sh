#!/bin/sh
set -eu

# ---- SSH setup ------------------------------------------------------------
# Hardened n8n image has no bash, so this runs under /bin/sh (busybox ash).
mkdir -p /run/sshd
if [ -n "${WORKSPACE_SSH_PASSWORD:-}" ]; then
    # The default ``node`` user owns uid 1000; we keep the username unchanged
    # since the hardened base image lacks usermod.
    echo "node:${WORKSPACE_SSH_PASSWORD}" | chpasswd
    sed -i 's/^PasswordAuthentication.*/PasswordAuthentication yes/' /etc/ssh/sshd_config
fi
/usr/sbin/sshd

# ---- N8N setup ------------------------------------------------------------
# First-time: $N8N_USER_FOLDER may not exist yet (PVC is empty) or the
# fsGroup hasn't set ownership right. Create + chown so n8n can write its
# SQLite DB + config files as uid 1000.
mkdir -p /home/workspace/.n8n
chown -R 1000:1000 /home/workspace/.n8n

# Persist the encryption key between restarts. n8n derives one on first
# launch and stores it at ~/.n8n/config. We read it from that file into an
# env var so the value sticks even if the PVC is inspected or the process
# is migrated — n8n logs a fresh one each launch otherwise, breaking
# previously-encrypted credentials.
CONFIG_FILE="/home/workspace/.n8n/config"
if [ -f "$CONFIG_FILE" ]; then
    EXISTING_KEY=$(grep -o '"encryptionKey"[[:space:]]*:[[:space:]]*"[^"]*"' "$CONFIG_FILE" 2>/dev/null | sed 's/.*"\([^"]*\)"$/\1/')
    if [ -n "${EXISTING_KEY:-}" ]; then
        export N8N_ENCRYPTION_KEY="$EXISTING_KEY"
    fi
fi

exec gosu 1000:1000 n8n start
