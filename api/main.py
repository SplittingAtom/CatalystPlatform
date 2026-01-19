"""FastAPI application for the Catalyst data platform."""

import math
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

# Load environment variables from .env file
def load_env_file():
    env_path = Path(__file__).parent.parent / ".env"
    if env_path.exists():
        import os
        with open(env_path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, _, value = line.partition("=")
                    os.environ.setdefault(key.strip(), value.strip())

load_env_file()

from api.routes import config, data, health, ingestion, metrics, namespaces, polars, query, tables
from api.middleware.metrics import PrometheusMiddleware
from core.catalog import Catalog
from core.metrics import init_app_info

app = FastAPI(
    title="Catalyst Data Platform API",
    description="Self-service data platform for Apache Iceberg tables on S3",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)

# Add Prometheus metrics middleware
app.add_middleware(PrometheusMiddleware)

# Global catalog instance
_catalog: Optional[Catalog] = None


def get_catalog() -> Catalog:
    """Get or create the global catalog instance."""
    global _catalog
    if _catalog is None:
        _catalog = Catalog()
        # Share catalog with route modules
        namespaces.set_catalog(_catalog)
        tables.set_catalog(_catalog)
        ingestion.set_catalog(_catalog)
        query.set_catalog(_catalog)
        data.set_catalog(_catalog)
        polars.set_catalog(_catalog)
    return _catalog


def sanitize_for_json(data: dict[str, Any]) -> dict[str, Any]:
    """Replace NaN and Inf values with None for JSON serialization."""
    def clean_value(v):
        if isinstance(v, float):
            if math.isnan(v) or math.isinf(v):
                return None
        return v

    return {
        key: [clean_value(v) for v in values] if isinstance(values, list) else values
        for key, values in data.items()
    }


# Include routers
app.include_router(health.router)
app.include_router(metrics.router)
app.include_router(config.router)
app.include_router(namespaces.router)
app.include_router(tables.router)
app.include_router(ingestion.router)
app.include_router(query.router)
app.include_router(data.router)
app.include_router(polars.router)


# Catalog tree endpoint at root level
@app.get("/catalog/tree", tags=["Catalog"])
def get_catalog_tree():
    """Get full catalog hierarchy as a tree."""
    catalog = get_catalog()
    return {"tree": catalog.get_catalog_tree()}


@app.on_event("startup")
async def startup_event():
    """Initialize catalog and metrics on startup."""
    import os
    catalog = get_catalog()
    catalog_type = os.getenv("CATALOG_DB_BACKEND", "sqlite")
    init_app_info(version="0.1.0", catalog_type=catalog_type)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
