"""FastAPI application factory."""

import logging
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import datasets, models
from app.api.envelope import register_exception_handlers
from app.catalyst import router as catalyst_router
from app.catalyst.context import detect_context
from app.config import Settings
from app.datasets.repository import DatasetRepository
from app.datasets.samples import seed_samples
from app.prediction.model_cache import ModelCache
from app.training.repository import ModelRepository

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    dataset_repo = DatasetRepository(settings.datasets_dir)
    model_repo = ModelRepository(settings.models_dir)

    seed_samples(dataset_repo, settings.sample_data_dir)
    model_repo.fail_interrupted()

    app = FastAPI(title="AutoML Studio", version="0.1.0")
    app.state.settings = settings
    app.state.dataset_repo = dataset_repo
    app.state.model_repo = model_repo
    app.state.model_cache = ModelCache(settings.model_cache_size)
    app.state.catalyst_ctx = detect_context()
    logger.info(
        "Catalyst context: deploy=%s repo=%s (%s/%s)",
        app.state.catalyst_ctx.deploy_available,
        app.state.catalyst_ctx.repo_available,
        app.state.catalyst_ctx.owner,
        app.state.catalyst_ctx.repo,
    )

    register_exception_handlers(app)
    app.include_router(datasets.router, prefix="/api")
    app.include_router(models.router, prefix="/api")
    app.include_router(catalyst_router.router, prefix="/api")
    _mount_frontend(app)
    return app


def _mount_frontend(app: FastAPI) -> None:
    """Serve the built SPA when present (container mode); no-op in dev."""
    static_dir = Path(os.environ.get("AUTOML_STATIC_DIR", "/opt/automl/static"))
    index = static_dir / "index.html"
    if not index.is_file():
        return
    assets = static_dir / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        candidate = (static_dir / path).resolve()
        if (
            path
            and candidate.is_file()
            and candidate.is_relative_to(static_dir.resolve())
        ):
            return FileResponse(candidate)
        return FileResponse(index)
