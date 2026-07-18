FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
        curl git build-essential openssh-server gosu && \
    rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir jupyterlab

# Configure SSH: password auth disabled by default, enabled at runtime when
# WORKSPACE_SSH_PASSWORD is provided by the per-workspace k8s Secret.
RUN mkdir -p /var/run/sshd && \
    sed -i 's/#PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config && \
    sed -i 's/#PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config && \
    ssh-keygen -A

RUN useradd -m -s /bin/bash -u 1000 workspace && passwd -l workspace

# Preinstalled zero-dependency Catalyst Data Lake client (catalyst_lake.sql/df)
COPY catalyst_lake.py /usr/local/lib/python3.12/site-packages/catalyst_lake.py

WORKDIR /home/workspace

EXPOSE 8888 22
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
CMD ["/entrypoint.sh"]
