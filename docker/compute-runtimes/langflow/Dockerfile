FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
        curl git build-essential openssh-server gosu && \
    rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir \
        "langflow-base[local]" \
        openai \
        langchain-openai \
        langchain-anthropic

RUN mkdir -p /var/run/sshd && \
    sed -i 's/#PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config && \
    sed -i 's/#PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config && \
    ssh-keygen -A

RUN useradd -m -s /bin/bash -u 1000 workspace && passwd -l workspace

ENV LANGFLOW_DATABASE_URL="sqlite:////home/workspace/.langflow/langflow.db" \
    LANGFLOW_CONFIG_DIR="/home/workspace/.langflow" \
    LANGFLOW_ALEMBIC_LOG_FILE="/home/workspace/.langflow/alembic.log"

# Make the alembic directory writable by the non-root user. Langflow still
# opens alembic.log via its package path by default, so pre-create the file
# in $LANGFLOW_ALEMBIC_LOG_FILE (writable) and chmod the in-package directory
# as a safety net for versions that ignore the env override.
RUN mkdir -p /home/workspace/.langflow && \
    touch /home/workspace/.langflow/alembic.log && \
    chown -R 1000:1000 /home/workspace/.langflow && \
    chmod -R a+rwX /usr/local/lib/python3.12/site-packages/langflow/alembic || true

WORKDIR /home/workspace

EXPOSE 7860 22
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
CMD ["/entrypoint.sh"]
