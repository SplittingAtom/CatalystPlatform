FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
        curl git build-essential openssh-server gosu && \
    rm -rf /var/lib/apt/lists/*

RUN curl -fsSL https://code-server.dev/install.sh | sh

RUN mkdir -p /var/run/sshd && \
    sed -i 's/#PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config && \
    sed -i 's/#PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config && \
    ssh-keygen -A

RUN useradd -m -s /bin/bash -u 1000 workspace && passwd -l workspace

WORKDIR /home/workspace

EXPOSE 8080 22
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
CMD ["/entrypoint.sh"]
