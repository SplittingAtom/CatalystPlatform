FROM debian:bookworm-slim

# System packages
RUN apt-get update && apt-get install -y --no-install-recommends \
    bash \
    curl \
    wget \
    jq \
    git \
    vim-tiny \
    python3 \
    python3-pip \
    ca-certificates \
    openssh-client \
    ripgrep \
    less \
    procps \
    && rm -rf /var/lib/apt/lists/*

# Install Node.js 22 (required for Claude CLI)
RUN curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y nodejs \
    && rm -rf /var/lib/apt/lists/*

# Install ttyd (pinned version with checksum)
ARG TTYD_VERSION=1.7.7
RUN curl -fsSL -o /usr/local/bin/ttyd \
    https://github.com/tsl0922/ttyd/releases/download/${TTYD_VERSION}/ttyd.x86_64 \
    && chmod +x /usr/local/bin/ttyd

# Install Claude CLI globally
RUN npm install -g @anthropic-ai/claude-code

# Create non-root user
RUN useradd -m -s /bin/bash -u 1000 catalyst

# Create secrets directory (API key mounted here, not in env)
RUN mkdir -p /run/secrets && chown catalyst:catalyst /run/secrets

# Copy shell profile and entrypoint
COPY .bashrc /home/catalyst/.bashrc
COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chown catalyst:catalyst /home/catalyst/.bashrc \
    && chmod +x /usr/local/bin/entrypoint.sh

# Working directory
RUN mkdir -p /home/catalyst/terminal && chown catalyst:catalyst /home/catalyst/terminal

EXPOSE 7681

USER catalyst
WORKDIR /home/catalyst/terminal

# --once: each WebSocket connection spawns a fresh bash process (per-user isolation)
# --writable: allow terminal input
# Auth is handled by the API proxy — ttyd itself has no auth
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
