# opencode — the Catalyst Foundry coding-agent runtime.
#
# ONE image backs BOTH Container definitions:
#   * opencode-web  → `opencode serve` (HTTP/web client behind the connect URL)
#   * opencode-tui  → the opencode TUI over the compute WebSocket terminal (ttyd)
# The shared entrypoint picks the mode from the injected CATALYST_RUNTIME slug.
#
# Data-capable base (DuckDB / Polars / PyIceberg / pandas) + Node + opencode +
# a baked global opencode.json (gateway provider + MCP) + an AGENTS.md primer.
#
# NOTHING secret or URL is baked: the provider baseURL/key, MCP url + key, and
# the lake/Foundry URLs are all `{env:...}`-interpolated from vars compute
# injects at spin-up. `docker inspect` of this image shows no credential.
#
# NOTE: the baked config + CLI live under /opt (NOT /home/workspace): the PVC
# is mounted over /home/workspace at runtime and would shadow anything baked
# there (same reason claude-code installs its CLI to /opt).
FROM git.atom.splittingatom.io/catalyst-containers/python3.12-ds:latest

ENV DEBIAN_FRONTEND=noninteractive

# Node 22 (opencode ships as an npm package with a native TUI).
RUN curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

# ttyd — serves the opencode TUI over HTTP+WebSocket for the opencode-tui
# surface (identical mechanism to the claude-code runtime).
RUN curl -fsSL "https://github.com/tsl0922/ttyd/releases/download/1.7.7/ttyd.x86_64" \
        -o /usr/local/bin/ttyd \
    && chmod +x /usr/local/bin/ttyd

# opencode CLI, installed to a system path so the PVC mount over
# /home/workspace can't shadow it.
RUN npm install -g opencode-ai@latest \
    && opencode --version

# Baked global config + primer, OUTSIDE /home/workspace so the PVC can't hide
# them. OPENCODE_CONFIG points opencode at the baked file; a project's own
# ./opencode.json still overrides it (project config wins over custom/global).
RUN mkdir -p /opt/opencode
COPY opencode.json /opt/opencode/opencode.json
COPY AGENTS.md /opt/opencode/AGENTS.md
# Headless run-to-completion driver (opencode-p1). Baked under /opt (NOT the
# PVC-shadowed /home/workspace) alongside the config it relies on.
COPY agent-run.sh /opt/opencode/agent-run.sh
RUN chmod -R a+rX /opt/opencode && chmod +x /opt/opencode/agent-run.sh

ENV OPENCODE_CONFIG=/opt/opencode/opencode.json \
    OPENCODE_DISABLE_AUTOUPDATE=1 \
    PATH="/usr/local/bin:/usr/bin:${PATH}"

COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

# 4096 = opencode serve (web); 7681 = ttyd (tui). The active port for an
# instance is CATALYST_EDITOR_PORT (= the Container definition's app_port).
EXPOSE 4096 7681 22
CMD ["/entrypoint.sh"]
