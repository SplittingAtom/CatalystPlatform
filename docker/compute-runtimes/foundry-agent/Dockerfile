# Reference Foundry Agent image (v1.4 D13). Serves the Foundry Agent Protocol
# on port 8099; headless (no UI). The foundry-agent-adapter IS the entrypoint.
FROM python:3.12-slim

RUN pip install --no-cache-dir fastapi==0.115.* "uvicorn[standard]==0.32.*" httpx==0.27.*

WORKDIR /opt/agent
COPY app.py /opt/agent/app.py

EXPOSE 8099
# Entrypoint supervisor: the adapter runs the protocol server. A user harness
# could instead implement /invoke,/chat,/healthz,/runs directly.
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8099"]
