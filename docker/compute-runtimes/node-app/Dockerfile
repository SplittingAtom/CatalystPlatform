# node-app — generic Run-from-repo Node.js application runner.
#
# Backs the builtin 'node-app' Container (supported_types: application).
# Same contract as python-app: repo cloned to /home/workspace by the
# provisioner, command injected as ["sh", "-c", app_command], no CMD here.
#
# Build + push: scripts/build-app-runtimes.sh
FROM node:22-slim

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    NPM_CONFIG_UPDATE_NOTIFIER=false

RUN apt-get update && apt-get install -y --no-install-recommends \
        git curl ca-certificates procps \
    && rm -rf /var/lib/apt/lists/*

# node:22-slim ships a uid-1000 "node" user — rename it to workspace and home
# it at the PVC mount path so it matches the provisioner's fsGroup=1000.
RUN usermod -l workspace -d /home/workspace -m node && groupmod -n workspace node

COPY foundry-app-run /usr/local/bin/foundry-app-run
RUN chmod 0755 /usr/local/bin/foundry-app-run

USER workspace
WORKDIR /home/workspace
