# Catalyst MCP-connection E2E test server (OAuth + API-key MCP mounts).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8080

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY server.py oauth_provider.py gates.py tools.py ./

RUN useradd --system --uid 10001 --no-create-home mcp
USER mcp

EXPOSE 8080

# PUBLIC_URL, API_KEY and ADMIN_KEY must be supplied by the environment.
CMD ["python", "server.py"]
