# python3.12-ds — shared data-science base for Catalyst Foundry runtimes.
#
# A reusable base (Python 3.12 + DuckDB / Polars / PyIceberg / pandas /
# PyArrow) that data-capable Container definitions build FROM: python-app
# (../python-app/) and the Catalyst Agent image (../catalyst-agent-pi/).
#
# Nothing secret or environment-specific is baked here — lake/model/MCP
# credentials arrive as env vars injected by compute at spin-up.
#
# Build + push (Forgejo OCI registry — NOT the retired localhost:30500):
#   scripts/build-app-runtimes.sh   (builds this base first, then the app runners)
FROM python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PIP_NO_CACHE_DIR=1 \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8

RUN apt-get update && apt-get install -y --no-install-recommends \
        git curl ca-certificates build-essential \
        openssh-server gosu \
        jq nano vim procps \
    && rm -rf /var/lib/apt/lists/*

# Data-plane libraries. DuckDB + PyIceberg (with S3 + PyArrow extras) +
# Polars + pandas give the agent an unmetered, local ad-hoc read path over
# lake Parquet in S3 — the fallback the primer points at.
RUN pip install --no-cache-dir \
        "duckdb>=1.1" \
        "polars>=1.0" \
        "pyiceberg[s3fs,pyarrow]>=0.7" \
        "pandas>=2.2" \
        "pyarrow>=17" \
        "s3fs>=2024.6.0"

# sshd (key-only by default; entrypoints may enable password auth via
# WORKSPACE_SSH_PASSWORD, mirroring the other runtimes).
RUN mkdir -p /var/run/sshd \
    && sed -i 's/#PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config \
    && sed -i 's/#PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config \
    && ssh-keygen -A

# Unprivileged workspace user (uid 1000) — matches the PVC fsGroup the
# provisioner sets so /home/workspace is writable.
RUN useradd -m -s /bin/bash -u 1000 workspace && passwd -l workspace

# Zero-dependency lake client, importable as `catalyst_lake` (reads the
# injected CATALYST_API_URL / CATALYST_API_KEY). Same helper the notebook
# runtimes ship.
COPY catalyst_lake.py /usr/local/lib/python3.12/site-packages/catalyst_lake.py

WORKDIR /home/workspace
