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

# ---- Catalyst bootstrap ---------------------------------------------------
# 1) Auto-import every workflows/*.json from the cloned project repo (git is
#    the source of truth). The CLI requires an ``id`` field — derive one from
#    the filename when missing. Import runs before the server starts.
# 2) Provision a ready-to-use Header Auth credential wired to the injected
#    Catalyst lake key so HTTP nodes work without manual setup.
if ls /home/workspace/workflows/*.json >/dev/null 2>&1; then
    for wf in /home/workspace/workflows/*.json; do
        node -e '
            const fs = require("fs");
            const p = process.argv[1];
            const w = JSON.parse(fs.readFileSync(p, "utf8"));
            if (!w.id) {
                w.id = p.split("/").pop().replace(/\.json$/, "").replace(/[^a-zA-Z0-9-]/g, "-").slice(0, 36);
                fs.writeFileSync(p, JSON.stringify(w, null, 2));
            }' "$wf" || continue
        gosu 1000:1000 n8n import:workflow --input="$wf" >/dev/null 2>&1 \
            && echo "catalyst: imported workflow $(basename "$wf")" \
            || echo "catalyst: workflow import failed for $(basename "$wf")"
    done
fi

if [ -n "${CATALYST_API_KEY:-}" ]; then
    # busybox mktemp requires the XXXXXX template at the END (no suffix)
    CRED_FILE=$(mktemp /tmp/catalyst-cred.XXXXXX)
    node -e '
        const fs = require("fs");
        fs.writeFileSync(process.argv[1], JSON.stringify([{
            id: "catalyst-api",
            name: "Catalyst API",
            type: "httpHeaderAuth",
            data: { name: "X-API-Key", value: process.env.CATALYST_API_KEY },
        }]));' "$CRED_FILE"
    chown 1000:1000 "$CRED_FILE"
    gosu 1000:1000 n8n import:credentials --input="$CRED_FILE" >/dev/null 2>&1 \
        && echo "catalyst: imported Catalyst API credential" \
        || echo "catalyst: credential import failed (use \$env expressions instead)"
    rm -f "$CRED_FILE"
fi

exec gosu 1000:1000 n8n start
