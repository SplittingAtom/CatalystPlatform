# automl-studio — the Catalyst Foundry AutoML Studio Application runtime.
#
# Backs the builtin 'automl-studio' Container (supported_types: application).
# One image serves the whole studio: the FastAPI backend trains XGBoost
# models in-container and serves the built React frontend as static files.
#
# Inside a Foundry workload the provisioner clones the project repo onto the
# PVC at /home/workspace (origin remote carries a managed PAT) and injects
# CATALYST_API_URL / CATALYST_API_KEY, which the studio uses for Feature
# Store imports, git artifact sync, and Model Serving deploys.
#
# Build + push: scripts/build-automl-studio.sh (context = apps/automl-studio)

# ── Stage 1: frontend build ──────────────────────────────────────────────────
FROM node:22-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ── Stage 2: runtime ─────────────────────────────────────────────────────────
FROM python:3.12-slim

ENV PIP_NO_CACHE_DIR=1 \
    PYTHONUNBUFFERED=1

# git for repo sync; libgomp1 for XGBoost.
RUN apt-get update && apt-get install -y --no-install-recommends \
        git libgomp1 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Keep in sync with backend/pyproject.toml. xgboost is pinned to the same
# minor the platform's catalyst-mlserver image ships, so deployed boosters
# load with the exact version that trained them.
RUN pip install \
        "fastapi>=0.115" \
        "httpx>=0.28.1" \
        "joblib>=1.5.3" \
        "openpyxl>=3.1.5" \
        "pandas>=3.0.5" \
        "python-multipart>=0.0.32" \
        "scikit-learn>=1.9.0" \
        "uvicorn[standard]>=0.51.0" \
        "xgboost>=3.2,<3.3"

# Everything bakes under /opt — the platform PVC mounts over /home/workspace.
COPY backend/app /opt/automl/backend/app
COPY backend/sample_data /opt/automl/backend/sample_data
COPY --from=frontend /build/dist /opt/automl/static

# Unprivileged user matching the PVC fsGroup the provisioner sets.
RUN useradd -m -s /bin/bash -u 1000 workspace && passwd -l workspace \
    && git config --system safe.directory /home/workspace

ENV AUTOML_STATIC_DIR=/opt/automl/static \
    AUTOML_DATA_DIR=/home/workspace/.automl-studio \
    AUTOML_REPO_ROOT=/home/workspace

USER workspace
WORKDIR /opt/automl/backend

EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
