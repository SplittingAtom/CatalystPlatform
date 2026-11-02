FROM python:3.11-slim-bookworm AS builder

WORKDIR /app

# Install build dependencies for psycopg2, cryptography, etc.
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc libpq-dev && rm -rf /var/lib/apt/lists/*

# constraints.txt fully pins the resolved dependency set (regenerate with:
# uv pip compile requirements.txt docker-extras.txt --python-version 3.11
#   --python-platform x86_64-unknown-linux-gnu -o constraints.txt
# after editing requirements.txt or docker-extras.txt) — without it, pip's
# resolver backtracks for an hour against the loose >= pins.
COPY requirements.txt constraints.txt docker-extras.txt ./
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt -c constraints.txt && \
    pip install --no-cache-dir --prefix=/install -r docker-extras.txt -c constraints.txt

FROM python:3.11-slim-bookworm

WORKDIR /app

# Runtime dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl libpq5 && rm -rf /var/lib/apt/lists/*

# Copy installed Python packages
COPY --from=builder /install /usr/local

# Copy application code
COPY api/ ./api/
COPY core/ ./core/
COPY config/ ./config/
COPY models/ ./models/
COPY reactor/ ./reactor/
COPY mcp_server/ ./mcp_server/
# catalyst-compute entrypoint (same image, services.compute.main:app)
COPY services/compute/ ./services/compute/
# models adapter entrypoint (same image, services.models.main:app)
COPY services/models/ ./services/models/
# serving control plane + router entrypoints (same image,
# services.serving.main:app / services.serving.router.main:app)
COPY services/serving/ ./services/serving/
COPY services/__init__.py ./services/__init__.py
# Builtin Container Dockerfile sources — the compute service seeds these into
# compute_runtimes.dockerfile at startup so builtins are editable in the UI.
COPY docker/compute-runtimes/ ./docker/compute-runtimes/

# Build provenance for GET /health/build — GIT_SHA comes from the deploy
# script (the build context has no .git); the stamp records image build time.
ARG GIT_SHA=unknown
ENV GIT_SHA=$GIT_SHA
RUN date -u +"%Y-%m-%dT%H:%M:%SZ" > /app/.build-time

# Create non-root user
RUN useradd -m -u 1000 catalyst

# Create DuckDB temp directory
RUN mkdir -p /mnt/duckdb-spillover && chown catalyst:catalyst /mnt/duckdb-spillover

# prometheus_client multiprocess mode: uvicorn --workers 2 would otherwise expose
# two unrelated per-worker registries on alternating scrapes (Prometheus reads
# the flapping as counter resets -> bogus rate()). Values go to mmap files here
# and /metrics merges them (core/metrics_registry.py). Fresh per container.
RUN mkdir -p /tmp/prometheus_multiproc && chown catalyst:catalyst /tmp/prometheus_multiproc
ENV PROMETHEUS_MULTIPROC_DIR=/tmp/prometheus_multiproc

USER catalyst

ENV POLARS_RTCOMPAT=1
EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --retries=5 --start-period=15s \
    CMD curl -sf http://localhost:8000/health || exit 1

CMD ["python", "-m", "uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
