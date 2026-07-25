FROM debian:bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
        apt-utils git curl ca-certificates sudo \
        build-essential \
        python3 python3-dev python3-venv \
        locales \
        openssh-server \
        gosu \
        jq nano vim \
    && sed -i 's/^# *\(en_US.UTF-8\)/\1/' /etc/locale.gen \
    && locale-gen \
    && rm -rf /var/lib/apt/lists/*

ENV LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8

# Node.js 22 for Claude CLI
RUN curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

# ttyd (web terminal)
RUN curl -fsSL "https://github.com/tsl0922/ttyd/releases/download/1.7.7/ttyd.x86_64" -o /usr/local/bin/ttyd \
    && chmod +x /usr/local/bin/ttyd

RUN mkdir -p /var/run/sshd \
    && sed -i 's/#PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config \
    && sed -i 's/#PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config \
    && ssh-keygen -A

RUN useradd -m -s /bin/bash -u 1000 workspace \
    && passwd -l workspace \
    && echo "workspace ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/workspace

# Install Claude Code CLI to /opt so it isn't shadowed by the PVC mount.
RUN mkdir -p /opt/claude-code && chown workspace:workspace /opt/claude-code
USER workspace
WORKDIR /home/workspace
RUN curl -fsSL https://claude.ai/install.sh | bash \
    && cp -rL /home/workspace/.local/share/claude /opt/claude-code/share \
    && cp -L  /home/workspace/.local/bin/claude   /opt/claude-code/claude \
    && chmod +x /opt/claude-code/claude

USER root

# The ttyd shell is a login shell: Debian's /etc/profile REASSIGNS PATH,
# discarding any ENV PATH prefix, and ~/.profile is shadowed by the PVC
# mounted over /home/workspace — so /opt/claude-code must be reachable via
# the default PATH. /usr/local/bin survives /etc/profile.
RUN ln -sf /opt/claude-code/claude /usr/local/bin/claude \
    && printf 'export PATH="/opt/claude-code:$PATH"\n' > /etc/profile.d/claude-code.sh

ENV PATH="/opt/claude-code:${PATH}" \
    DISABLE_AUTOUPDATER=1

EXPOSE 7681 22
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
CMD ["/entrypoint.sh"]
