# catalyst-agent-pi — the Catalyst Agents conversational Runtime (spec fc2ee8af).
#
# One pod per (user, workspace) runs Pi (@earendil-works/pi-coding-agent) in RPC
# mode behind the foundry-agent-adapter, which speaks the Foundry Agent Protocol
# (/healthz, /invoke, /chat, /runs + /sessions/*) to the compute invocation path.
#
# Data-capable base (DuckDB / Polars / PyIceberg / pandas) + Node 22 + pinned Pi
# + the adapter. NOTHING secret or URL is baked: the gateway base URLs + keys,
# the MCP url + key, and the lake URL are rendered at boot from the env compute
# injects at spin-up (the adapter writes models.json / mcp.json / settings.json
# with $VAR credential references). `docker history` shows no credential.
#
# Baked files live under /opt (NOT /home/workspace): the PVC is mounted over
# /home/workspace at runtime and would shadow anything placed there. Pi's
# sessions (its working copy of history, D4) go on the PV at
# /home/workspace/.pi/sessions; the agent dir with rendered config stays on the
# ephemeral container filesystem.
FROM git.atom.splittingatom.io/catalyst-containers/python3.12-ds:latest

ENV DEBIAN_FRONTEND=noninteractive

# Node 22 (Pi requires >= 22.19). nodesource tracks the latest 22.x; the
# version gate below fails the build if the channel ever regresses.
RUN curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs ripgrep \
    && rm -rf /var/lib/apt/lists/* \
    && node -e 'const [a,b,c]=process.versions.node.split(".").map(Number); if (a<22||(a===22&&(b<19))) { console.error("node "+process.versions.node+" < 22.19.0"); process.exit(1) }'

# Pi, pinned. --ignore-scripts: no postinstall hooks run at build time.
ARG PI_VERSION=0.99.2
RUN npm install -g --ignore-scripts "@earendil-works/pi-coding-agent@${PI_VERSION}" \
    && pi --version

# Adapter runtime deps (the base image is data-science only).
RUN pip install --no-cache-dir "fastapi>=0.115,<1" "uvicorn[standard]>=0.32,<1" "httpx>=0.27,<1"

# Adapter package + Pi config templates, baked under /opt.
RUN mkdir -p /opt/foundry-agent-adapter/foundry_agent_adapter /opt/pi/template/extensions /opt/pi/agent
COPY adapter/foundry_agent_adapter/__init__.py /opt/foundry-agent-adapter/foundry_agent_adapter/__init__.py
COPY adapter/foundry_agent_adapter/settings.py /opt/foundry-agent-adapter/foundry_agent_adapter/settings.py
COPY adapter/foundry_agent_adapter/pi_config.py /opt/foundry-agent-adapter/foundry_agent_adapter/pi_config.py
COPY adapter/foundry_agent_adapter/pi_version.py /opt/foundry-agent-adapter/foundry_agent_adapter/pi_version.py
COPY adapter/foundry_agent_adapter/main.py /opt/foundry-agent-adapter/foundry_agent_adapter/main.py
COPY adapter/foundry_agent_adapter/protocol.py /opt/foundry-agent-adapter/foundry_agent_adapter/protocol.py
COPY adapter/foundry_agent_adapter/pi_rpc.py /opt/foundry-agent-adapter/foundry_agent_adapter/pi_rpc.py
COPY adapter/foundry_agent_adapter/sessions.py /opt/foundry-agent-adapter/foundry_agent_adapter/sessions.py
COPY adapter/foundry_agent_adapter/turns.py /opt/foundry-agent-adapter/foundry_agent_adapter/turns.py
COPY adapter/foundry_agent_adapter/runs.py /opt/foundry-agent-adapter/foundry_agent_adapter/runs.py
COPY adapter/foundry_agent_adapter/history.py /opt/foundry-agent-adapter/foundry_agent_adapter/history.py
COPY adapter/foundry_agent_adapter/materialize.py /opt/foundry-agent-adapter/foundry_agent_adapter/materialize.py
COPY pi-config/extensions/catalyst-approval.ts /opt/pi/template/extensions/catalyst-approval.ts
COPY pi-config/extensions/catalyst-policy.ts /opt/pi/template/extensions/catalyst-policy.ts
COPY pi-config/extensions/catalyst-artifacts.ts /opt/pi/template/extensions/catalyst-artifacts.ts
COPY pi-config/extensions/catalyst-memory.ts /opt/pi/template/extensions/catalyst-memory.ts
COPY pi-config/models.template.json /opt/pi/template/models.template.json
COPY pi-config/mcp.template.json /opt/pi/template/mcp.template.json
COPY pi-config/AGENTS.md /opt/pi/template/AGENTS.md
COPY entrypoint.sh /entrypoint.sh
RUN chmod -R a+rX /opt/foundry-agent-adapter /opt/pi/template \
    && chown -R workspace:workspace /opt/pi/agent \
    && chmod +x /entrypoint.sh \
    && python -c "import json,sys; [json.load(open(f)) for f in sys.argv[1:]]" \
         /opt/pi/template/models.template.json /opt/pi/template/mcp.template.json

# Non-secret paths/toggles only (the build script's hygiene check enforces this).
ENV PI_CODING_AGENT_DIR=/opt/pi/agent \
    PI_CODING_AGENT_SESSION_DIR=/home/workspace/.pi/sessions \
    FOUNDRY_PI_TEMPLATE_DIR=/opt/pi/template \
    FOUNDRY_PI_EXTENSIONS=/opt/pi/template/extensions/catalyst-approval.ts,/opt/pi/template/extensions/catalyst-artifacts.ts,/opt/pi/template/extensions/catalyst-memory.ts \
    FOUNDRY_WORKSPACE_DIR=/home/workspace \
    PI_OFFLINE=1 \
    PI_SKIP_VERSION_CHECK=1 \
    PI_TELEMETRY=0 \
    PYTHONPATH=/opt/foundry-agent-adapter \
    PATH="/usr/local/bin:/usr/bin:${PATH}"

# 8099 = the Foundry Agent Protocol port (the Container definition's app_port;
# the provisioner injects it as CATALYST_EDITOR_PORT). No editor, no ingress.
EXPOSE 8099
CMD ["/entrypoint.sh"]
