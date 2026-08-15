"""Catalyst integration routes: status, feature-store import, save, deploy."""

import json
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import (
    get_catalyst_ctx,
    get_dataset_repo,
    get_model_repo,
    get_settings,
)
from app.api.envelope import AppError, ok
from app.catalyst import git_sync, lake, serving
from app.catalyst.context import CatalystContext
from app.catalyst.schemas import (
    CatalystStatus,
    DeployRequest,
    ImportRequest,
    SaveResult,
)
from app.catalyst.signature import build_signature, deployable_reason
from app.config import Settings
from app.datasets.repository import DatasetRepository
from app.training.export import PREDICT_SCRIPT, _readme
from app.training.repository import ModelRepository
from app.training.schemas import ModelMeta

router = APIRouter(prefix="/catalyst", tags=["catalyst"])

SettingsDep = Annotated[Settings, Depends(get_settings)]
DatasetRepoDep = Annotated[DatasetRepository, Depends(get_dataset_repo)]
ModelRepoDep = Annotated[ModelRepository, Depends(get_model_repo)]


ContextDep = Annotated[CatalystContext, Depends(get_catalyst_ctx)]


@router.get("/status")
def status(ctx: ContextDep) -> dict:
    return ok(
        CatalystStatus(
            lake_available=ctx.lake_available,
            repo_available=ctx.repo_available,
            deploy_available=ctx.deploy_available,
            owner=ctx.owner,
            repo=ctx.repo,
        ).model_dump()
    )


@router.get("/feature-sources")
def feature_sources(ctx: ContextDep) -> dict:
    return ok([s.model_dump() for s in lake.list_feature_sources(ctx)])


@router.post("/import")
def import_source(
    request: ImportRequest, ctx: ContextDep, dataset_repo: DatasetRepoDep
) -> dict:
    source, df = lake.fetch_source_dataframe(ctx, request.source_id)
    meta = dataset_repo.save(df, name=source.name, source="featurestore")
    return ok(meta.model_dump())


def _require_complete(model_repo: ModelRepository, model_id: str) -> ModelMeta:
    meta = model_repo.get(model_id)
    if meta is None:
        raise AppError("MODEL_NOT_FOUND", "That model doesn't exist.", status_code=404)
    if meta.status != "complete":
        raise AppError(
            "MODEL_NOT_READY", "That model hasn't finished training.", status_code=409
        )
    return meta


def _model_slug(meta: ModelMeta) -> str:
    base = (meta.label or f"{meta.target_column}-model").lower()
    cleaned = "".join(c if c.isalnum() or c == "-" else "-" for c in base).strip("-")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"m-{cleaned}" if cleaned else "model"
    return f"{cleaned[:50]}-{meta.id.removeprefix('mdl_')[:8]}"


@router.post("/models/{model_id}/save")
def save_to_project(
    model_id: str,
    ctx: ContextDep,
    model_repo: ModelRepoDep,
    settings: SettingsDep,
) -> dict:
    """Commit the model's scoring artifacts to the project repo /models."""
    meta = _require_complete(model_repo, model_id)
    artifact = model_repo.load_artifact(model_id)
    slug = _model_slug(meta)
    target = git_sync.repo_relative_dir(ctx, "models", slug)

    booster = bytes(artifact["model"].get_booster().save_raw(raw_format="json"))
    files = {
        "model.json": booster,
        "feature_spec.json": artifact["spec"].model_dump_json(indent=2).encode(),
        "signature.json": json.dumps(
            build_signature(artifact["spec"]), indent=2
        ).encode(),
        "metrics.json": json.dumps(
            {
                "model_id": meta.id,
                "label": meta.label,
                "dataset": meta.dataset_name,
                "target_column": meta.target_column,
                "task": meta.task,
                "metrics": meta.metrics,
                "n_rows_used": meta.n_rows_used,
                "created_at": meta.created_at,
            },
            indent=2,
        ).encode(),
        "predict.py": PREDICT_SCRIPT.encode(),
        "README.md": _readme(meta).encode(),
    }
    interval = artifact.get("interval_model")
    if interval is not None:
        files["interval_model.json"] = bytes(
            interval.get_booster().save_raw(raw_format="json")
        )
    for name, content in files.items():
        (target / name).write_bytes(content)

    sha = git_sync.commit_and_push(
        ctx,
        tuple(target / name for name in files),
        f"feat(automl): save model '{meta.label or meta.target_column}' ({meta.id})",
    )
    return ok(
        SaveResult(
            repo_path=f"models/{slug}",
            commit_sha=sha,
            files=tuple(sorted(files)),
        ).model_dump()
    )


@router.post("/models/{model_id}/deploy")
def deploy_model(
    model_id: str,
    request: DeployRequest,
    ctx: ContextDep,
    model_repo: ModelRepoDep,
    settings: SettingsDep,
) -> dict:
    meta = _require_complete(model_repo, model_id)
    artifact = model_repo.load_artifact(model_id)
    reason = deployable_reason(artifact["spec"])
    if reason is not None:
        raise AppError("MODEL_NOT_SERVABLE", reason, status_code=422)
    booster = bytes(artifact["model"].get_booster().save_raw(raw_format="json"))
    info = serving.start_deploy(
        ctx,
        request,
        booster,
        build_signature(artifact["spec"]),
        description=f"AutoML Studio model {meta.id} — predicts "
        f"{meta.target_column} from {meta.dataset_name}.",
    )
    model_dir = settings.models_dir / model_id
    return ok(serving.save_deployment(model_dir, info).model_dump())


@router.get("/models/{model_id}/deployment")
def deployment_status(
    model_id: str,
    ctx: ContextDep,
    model_repo: ModelRepoDep,
    settings: SettingsDep,
) -> dict:
    _require_complete(model_repo, model_id)
    model_dir = settings.models_dir / model_id
    info = serving.load_deployment(model_dir)
    if info is None:
        return ok(None)
    refreshed = serving.refresh_deployment(ctx, info)
    if refreshed != info:
        serving.save_deployment(model_dir, refreshed)
    return ok(refreshed.model_dump())


@router.get("/models/{model_id}/deployability")
def deployability(model_id: str, ctx: ContextDep, model_repo: ModelRepoDep) -> dict:
    _require_complete(model_repo, model_id)
    artifact = model_repo.load_artifact(model_id)
    reason = deployable_reason(artifact["spec"])
    return ok({"deployable": reason is None and ctx.deploy_available, "reason": reason})
