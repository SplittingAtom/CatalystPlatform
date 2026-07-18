# Pull su-exec from a vanilla Alpine builder — the official n8n image is a
# Docker Hardened Image with the package manager stripped, so we can't apk-add
# tools into it.
FROM alpine:3.22 AS tools
RUN apk add --no-cache su-exec

# Base on the official n8n image so we inherit a working node_modules tree
# (isolated-vm etc. are pre-compiled). Alpine-based, n8n pre-installed.
FROM n8nio/n8n:latest

USER root

# The hardened image ships sshd, chpasswd, ssh-keygen, sed, passwd, tini —
# enough for our entrypoint. It lacks bash and any privilege-drop tool, so we
# bring in su-exec from the builder stage and write the entrypoint in POSIX
# sh. Symlinked as /usr/local/bin/gosu for consistency with the other
# Catalyst runtimes.
COPY --from=tools /sbin/su-exec /usr/local/bin/su-exec
RUN ln -sf /usr/local/bin/su-exec /usr/local/bin/gosu

# The default ``node`` user (uid 1000) is kept — we can't usermod here — but
# its home is relocated to /home/workspace so Catalyst's PVC mount works the
# same way it does for the other runtimes. sed is present; chown handles the
# directory itself.
RUN sed -i 's|:/home/node:|:/home/workspace:|' /etc/passwd && \
    mkdir -p /home/workspace/.n8n && \
    chown -R 1000:1000 /home/workspace

# Configure sshd: no root login, password auth toggled on at runtime iff
# WORKSPACE_SSH_PASSWORD is injected. The hardened image is missing the
# ``sshd`` privsep user and its empty chroot dir; sshd refuses to start
# without them, so we add them explicitly here.
RUN mkdir -p /var/run/sshd /var/empty && \
    chown root:root /var/empty && chmod 755 /var/empty && \
    echo 'sshd:x:22:22:sshd:/var/empty:/sbin/nologin' >> /etc/passwd && \
    echo 'sshd:x:22:' >> /etc/group && \
    ssh-keygen -A && \
    sed -i 's/#\?PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config && \
    sed -i 's/#\?PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config

# n8n config — everything on the PVC so workspaces survive restarts.
# N8N_SECURE_COOKIE=false because Catalyst terminates TLS at the ingress and
# the container serves plain HTTP. N8N_USER_MANAGEMENT_DISABLED=true so the
# Open button drops the user straight into the UI (matches the other
# runtimes).
ENV HOME=/home/workspace \
    N8N_USER_FOLDER=/home/workspace/.n8n \
    N8N_PORT=5678 \
    N8N_HOST=0.0.0.0 \
    N8N_LISTEN_ADDRESS=0.0.0.0 \
    N8N_LOG_LEVEL=info \
    N8N_SECURE_COOKIE=false \
    N8N_USER_MANAGEMENT_DISABLED=true \
    N8N_DIAGNOSTICS_ENABLED=false \
    N8N_BLOCK_ENV_ACCESS_IN_NODE=false

WORKDIR /home/workspace

EXPOSE 5678 22

# Override the upstream ``tini -- /docker-entrypoint.sh`` so our wrapper runs
# sshd and starts n8n under the node/workspace user.
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
ENTRYPOINT []
CMD ["/entrypoint.sh"]
