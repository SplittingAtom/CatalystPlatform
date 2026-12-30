"""Registry API: Models and Model Versions (spec fb278c86, D4-D7).

All authorization decisions live here (compute/models precedent — the BFF
proxies without branching): read requires repo visibility, write requires
repo push/admin, resolved against Forgejo fail-closed.

Version registration funnels every source through the same gate: stage ->
static inspection (signature hard-reject) -> store to MinIO -> version row.
The sandboxed load-check (upload-validation ticket) slots in after the
static inspection.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Optional

from fastapi import (APIRouter, Depends, File, Form, HTTPException, Request,
                     UploadFile)
from pydantic import BaseModel, Field, field_validator

from api.middleware.auth import get_current_user
from core.compute.forgejo_authz import forgejo_username_for
from models.auth import CurrentUser
from services.serving.artifacts import (ArtifactDeleteError,
                                        ArtifactTooLargeError, artifact_key,
                                        stage_upload)
from services.serving.authz import (ForgePathError, check_forge_ref,
                                    check_forge_segment, check_project_access)
from services.serving.deployment_access import NAME_NOT_AVAILABLE, visible
from services.serving.events import publish_serving_event
from services.serving.mlmodel import (BARE_BOOSTER_EXTENSIONS,
                                      INFER_SIGNATURE_FIX, ArtifactInspection,
                                      inspect_mlflow_tar,
                                      parse_sidecar_signature,
                                      wrap_bare_booster)
from services.serving.repository import ModelInUseError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workspaces/{workspace}/projects/{project}/models",
                   tags=["serving-registry"])

_SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{0,62}$")


class ModelCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str = Field(min_length=1, max_length=63)
    description: str = Field(default="", max_length=2000)


def _state(request: Request):
    return request.app.state


async def _require_access(request: Request, user: CurrentUser,
                          workspace: str, project: str, *, write: bool) -> None:
    allowed = await check_project_access(
        _state(request).authz, user, workspace, project, write=write)
    if not allowed:
        raise HTTPException(
            status_code=403,
            detail=("You need write access to this project to manage its models"
                    if write else "You do not have access to this project"),
        )


def _model_or_404(request: Request, workspace: str, project: str, slug: str) -> dict:
    model = _state(request).registry.get_model(workspace, project, slug)
    if model is None:
        raise HTTPException(status_code=404, detail=f"model '{slug}' not found")
    return model


def _visible_deployment(deployment: Optional[dict], user: CurrentUser) -> Optional[dict]:
    """None for a private deployment of someone else's (CAT-399): the model
    then reads like one that is not deployed."""
    return deployment if visible(deployment, user) else None


def _public_model(model: dict, deployment: Optional[dict] = None) -> dict:
    out = {k: v for k, v in model.items()}
    if deployment is not None:
        out["deployment"] = deployment
    return out


# -- models ----------------------------------------------------------------

@router.get("")
async def list_models(
    request: Request, workspace: str, project: str,
    user: CurrentUser = Depends(get_current_user),
):
    await _require_access(request, user, workspace, project, write=False)
    state = _state(request)
    deployments = {d["model_id"]: d
                   for d in state.deployments.list_for_project(workspace, project)}
    return {
        "models": [
            _public_model(m, _visible_deployment(deployments.get(m["id"]), user))
            for m in state.registry.list_models(workspace, project)
        ]
    }


@router.post("", status_code=201)
async def register_model(
    request: Request, workspace: str, project: str, body: ModelCreate,
    user: CurrentUser = Depends(get_current_user),
):
    await _require_access(request, user, workspace, project, write=True)
    if not _SLUG_RE.match(body.slug):
        raise HTTPException(
            status_code=400,
            detail="Model slug must be lowercase letters, numbers, and hyphens, "
                   "starting with a letter (max 63 chars)",
        )
    state = _state(request)
    if state.registry.get_model(workspace, project, body.slug) is not None:
        raise HTTPException(
            status_code=409,
            detail=f"a model named '{body.slug}' already exists in this project")
    model = state.registry.create_model(
        workspace=workspace, project=project, name=body.name, slug=body.slug,
        description=body.description, created_by=str(user.id),
        created_by_email=user.email,
    )
    publish_serving_event(
        "serving.model.registered", model["id"],
        {"workspace": workspace, "project": project, "slug": body.slug,
         "name": body.name},
        actor_id=str(user.id), actor_name=user.email,
    )
    return _public_model(model)


@router.get("/{slug}")
async def get_model(
    request: Request, workspace: str, project: str, slug: str,
    user: CurrentUser = Depends(get_current_user),
):
    await _require_access(request, user, workspace, project, write=False)
    model = _model_or_404(request, workspace, project, slug)
    state = _state(request)
    deployment = _visible_deployment(state.deployments.get_by_model(model["id"]), user)
    versions = state.registry.list_versions(model["id"])
    return {**_public_model(model, deployment), "versions": versions}


@router.delete("/{slug}", status_code=204)
async def delete_model(
    request: Request, workspace: str, project: str, slug: str,
    user: CurrentUser = Depends(get_current_user),
):
    """Delete a model with its versions, its files, and the history of its
    removed deployments. Refused (409) while a deployment exists (delete the
    deployment first). The files go first: when storage refuses, the answer
    is 502, the model stays, and the same request can be repeated."""
    await _require_access(request, user, workspace, project, write=True)
    model = _model_or_404(request, workspace, project, slug)
    state = _state(request)
    if state.artifacts is None:
        raise HTTPException(
            status_code=503,
            detail="artifact storage is unavailable; the model was not deleted")
    deployment = state.deployments.get_by_model(str(model["id"]))
    if deployment is not None and not visible(deployment, user):
        raise HTTPException(status_code=409, detail=NAME_NOT_AVAILABLE)
    prefix = f"{workspace}/{project}/{slug}/"
    try:
        state.registry.delete_model(
            model["id"],
            remove_files=lambda: state.artifacts.delete_prefix(prefix))
    except ModelInUseError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ArtifactDeleteError as e:
        logger.error("model delete stopped, files left under %s: %s",
                     prefix, e.failed)
        raise HTTPException(
            status_code=502,
            detail=(f"{len(e.failed)} of the model's files could not be removed "
                    "from storage, so the model was not deleted. Versions whose "
                    "file is gone can no longer be deployed. Delete the model "
                    "again to finish."))
    except HTTPException:
        raise
    except Exception as e:
        logger.error("model delete failed for %s: %s", prefix, e)
        raise HTTPException(
            status_code=502,
            detail="the model could not be deleted (storage or database "
                   "error); nothing was removed from the registry. Delete the "
                   "model again to retry.")
    publish_serving_event(
        "serving.model.deleted", model["id"],
        {"workspace": workspace, "project": project, "slug": slug},
        actor_id=str(user.id), actor_name=user.email,
    )


# -- versions --------------------------------------------------------------

@router.get("/{slug}/versions")
async def list_versions(
    request: Request, workspace: str, project: str, slug: str,
    user: CurrentUser = Depends(get_current_user),
):
    await _require_access(request, user, workspace, project, write=False)
    model = _model_or_404(request, workspace, project, slug)
    return {"versions": _state(request).registry.list_versions(model["id"])}


@router.post("/{slug}/versions", status_code=201)
async def upload_version(
    request: Request, workspace: str, project: str, slug: str,
    file: UploadFile = File(...),
    signature: Optional[str] = Form(default=None),
    source: str = Form(default="upload"),
    source_detail: Optional[str] = Form(default=None),
    user: CurrentUser = Depends(get_current_user),
):
    """Register a new immutable version from an uploaded artifact.

    Accepts a tarred MLflow model directory, or a bare XGBoost booster
    (.ubj/.json/.bst) with a ``signature`` sidecar. Unsigned models are
    rejected with the infer_signature fix (D6).
    """
    await _require_access(request, user, workspace, project, write=True)
    model = _model_or_404(request, workspace, project, slug)
    state = _state(request)
    cfg = state.config

    detail = _parse_source_detail(source_detail)
    filename = (file.filename or "artifact").rsplit("/", 1)[-1]

    try:
        staged = stage_upload(file.file, max_bytes=cfg.artifact_max_bytes)
    except ArtifactTooLargeError as e:
        raise HTTPException(status_code=413, detail=str(e))

    return await _register_staged_version(
        state, model, workspace=workspace, project=project, slug=slug,
        staged=staged, filename=filename, sidecar_signature=signature,
        source=source, source_detail=detail, user=user)


async def _register_staged_version(
    state, model: dict, *, workspace: str, project: str, slug: str,
    staged, filename: str, sidecar_signature: Optional[str],
    source: str, source_detail: dict, user: CurrentUser,
    source_commit: Optional[str] = None, on_stored=None,
) -> dict:
    """The single validation funnel every source goes through (D6):
    inspect/wrap -> store -> version row -> sandbox load-check.

    ``source_commit`` is the project commit the file was read at;
    ``on_stored`` is called with the version row before the load-check, which
    is how a registration learns its version even when it is then rejected
    (CAT-392)."""
    cfg = state.config
    wrapped_path: Optional[str] = None
    try:
        staged, inspection, wrapped_path = _inspect_or_wrap(
            staged, filename, sidecar_signature, cfg.artifact_max_bytes)
        if not inspection.ok:
            raise HTTPException(status_code=400, detail=inspection.message)

        version_number = state.registry.next_version_number(model["id"])
        key = artifact_key(workspace, project, slug, version_number)
        try:
            state.artifacts.put(staged, key)
        except Exception as e:
            logger.error("artifact store write failed (%s): %s", key, e)
            raise HTTPException(
                status_code=502, detail="failed to store the artifact")

        version = state.registry.create_version(
            model_id=model["id"], version=version_number,
            flavor=inspection.flavor, artifact_key=key,
            artifact_size=staged.size, content_sha256=staged.sha256,
            signature=json.dumps(inspection.signature),
            source=source if source in {"upload", "repo", "runtime_pv",
                                        "forgejo_package"} else "upload",
            source_detail=json.dumps({**source_detail, "filename": filename,
                                      "kind": inspection.kind}),
            validation_status="validating",
            validation_message="static checks passed; sandbox load-check running",
            created_by=str(user.id),
            **({"source_commit": source_commit} if source_commit else {}),
        )
        if on_stored is not None:
            on_stored(version)
        version = await _sandbox_validate(state, version)
        publish_serving_event(
            "serving.version.registered", model["id"],
            {"workspace": workspace, "project": project, "slug": slug,
             "version": version_number, "flavor": inspection.flavor},
            actor_id=str(user.id), actor_name=user.email,
        )
        return version
    finally:
        staged.cleanup()
        if wrapped_path and wrapped_path != staged.path:
            import os
            try:
                os.unlink(wrapped_path)
            except OSError:
                pass


class VersionFromRuntime(BaseModel):
    runtime_id: str = Field(min_length=8, max_length=64)
    path: str = Field(min_length=1, max_length=1024)
    signature: Optional[str] = None


@router.post("/{slug}/versions/from-runtime", status_code=201)
async def version_from_runtime(
    request: Request, workspace: str, project: str, slug: str,
    body: VersionFromRuntime,
    user: CurrentUser = Depends(get_current_user),
):
    """Register a version straight from a running Development Runtime's PV
    (D7): no git push. Compute enforces owner-only/running-only/1 GB and
    argv-only exec; the fetch is audited via
    ``serving.artifact.fetched_from_runtime``."""
    import io

    import httpx

    await _require_access(request, user, workspace, project, write=True)
    state = _state(request)
    model = _model_or_404(request, workspace, project, slug)
    cfg = state.config

    jwt = request.headers.get("Authorization", "")
    try:
        async with httpx.AsyncClient(timeout=300) as client:
            resp = await client.get(
                f"{cfg.compute_url}/runtimes/{body.runtime_id}/pv-files/archive",
                params={"path": body.path}, headers={"Authorization": jwt})
    except httpx.HTTPError as e:
        raise HTTPException(
            status_code=502, detail=f"could not reach the runtime: {type(e).__name__}")
    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail", resp.text[:200])
        except Exception:
            detail = resp.text[:200]
        raise HTTPException(status_code=resp.status_code, detail=str(detail))

    try:
        staged = stage_upload(io.BytesIO(resp.content), max_bytes=cfg.artifact_max_bytes)
    except ArtifactTooLargeError as e:
        raise HTTPException(status_code=413, detail=str(e))

    filename = body.path.rsplit("/", 1)[-1]
    version = await _register_staged_version(
        state, model, workspace=workspace, project=project, slug=slug,
        staged=staged, filename=filename, sidecar_signature=body.signature,
        source="runtime_pv",
        source_detail={"runtime_id": body.runtime_id, "path": body.path},
        user=user)
    publish_serving_event(
        "serving.artifact.fetched_from_runtime", model["id"],
        {"workspace": workspace, "project": project, "model": slug,
         "runtime_id": body.runtime_id, "path": body.path,
         "version": version["version"], "bytes": version["artifact_size"]},
        actor_id=str(user.id), actor_name=user.email)
    return version


class VersionFromForge(BaseModel):
    kind: str = Field(pattern=r"^(repo|package)$")
    # repo source: path within the project repo (+ optional ref)
    path: Optional[str] = Field(default=None, max_length=1024)
    ref: Optional[str] = Field(default=None, max_length=128)
    # package source: generic-package coordinates
    package: Optional[str] = Field(default=None, max_length=200)
    package_version: Optional[str] = Field(default=None, max_length=100)
    package_file: Optional[str] = Field(default=None, max_length=200)
    signature: Optional[str] = None

    # Refused here, so an unsafe value never reaches Forgejo (CAT-382).
    @field_validator("path", "package", "package_version", "package_file", "ref")
    @classmethod
    def _inside_scope(cls, v: Optional[str], info) -> Optional[str]:
        if not v:
            return v
        try:
            if info.field_name == "ref":
                return check_forge_ref(v)
            for segment in (v.split("/") if info.field_name == "path" else [v]):
                check_forge_segment(segment)
        except ForgePathError as e:
            raise ValueError(str(e)) from e
        return v


@router.post("/{slug}/versions/from-forge", status_code=201)
async def version_from_forge(
    request: Request, workspace: str, project: str, slug: str,
    body: VersionFromForge,
    user: CurrentUser = Depends(get_current_user),
):
    """Register a version from the project repo (raw path, LFS-resolved by
    Forgejo) or a Forgejo generic package — both through the same validation
    funnel (D6). The file is read with the CALLER's Forgejo rights, super-admins
    included, never the admin token's (CAT-382)."""
    import io

    await _require_access(request, user, workspace, project, write=True)
    state = _state(request)
    model = _model_or_404(request, workspace, project, slug)
    cfg = state.config

    username = forgejo_username_for(user.email or "")
    limit = cfg.artifact_max_bytes
    if body.kind == "repo":
        if not body.path:
            raise HTTPException(status_code=400, detail="repo source requires path")
        fetch = state.authz.fetch_repo_file(
            workspace, project, body.path, ref=body.ref or "",
            username=username, max_bytes=limit)
        filename = body.path.rsplit("/", 1)[-1]
        detail = {"path": body.path, "ref": body.ref or ""}
        source = "repo"
    else:
        if not (body.package and body.package_version and body.package_file):
            raise HTTPException(
                status_code=400,
                detail="package source requires package, package_version, package_file")
        fetch = state.authz.fetch_package_file(
            workspace, body.package, body.package_version, body.package_file,
            username=username, max_bytes=limit)
        filename = body.package_file
        detail = {"package": body.package, "package_version": body.package_version,
                  "package_file": body.package_file}
        source = "forgejo_package"

    try:
        payload = await fetch
    except ForgePathError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=413, detail=str(e))
    except Exception as e:
        logger.error("forge fetch failed (%s %s/%s): %s", source, workspace, project, e)
        raise HTTPException(status_code=502, detail="could not fetch from Forgejo")

    staged = stage_upload(io.BytesIO(payload), max_bytes=cfg.artifact_max_bytes)
    return await _register_staged_version(
        state, model, workspace=workspace, project=project, slug=slug,
        staged=staged, filename=filename, sidecar_signature=body.signature,
        source=source, source_detail=detail, user=user)


async def _sandbox_validate(state, version: dict) -> dict:
    """Run the sandboxed load-check (D6) and land the outcome on the version
    row. Rejection -> 400 (row kept as evidence); sandbox infra failure ->
    502 with the row left 'validating' (fail-closed: never silently valid)."""
    from services.serving.validation import SandboxError

    validator = getattr(state, "validator", None)
    if validator is None:
        # Explicitly disabled (dev/test): static checks are the whole gate.
        return state.registry.set_validation(
            str(version["id"]), status="valid",
            message="static checks passed (sandbox disabled)") or version
    try:
        verdict = await validator.run(str(version["id"]))
    except SandboxError as e:
        logger.error("sandbox validation infra failure for %s: %s",
                     version["id"], e)
        state.registry.set_validation(
            str(version["id"]), status="validating",
            message=f"sandbox could not run: {e}")
        raise HTTPException(
            status_code=502,
            detail=f"validation could not run ({e}); the version was stored "
                   "but is not deployable — retry the upload")
    if not verdict.ok:
        state.registry.set_validation(
            str(version["id"]), status="rejected", message=verdict.message)
        raise HTTPException(status_code=400, detail=verdict.message)
    return state.registry.set_validation(
        str(version["id"]), status="valid",
        message=f"sandbox load-check passed ({verdict.implementation})") or version


def _parse_source_detail(raw: Optional[str]) -> dict:
    """Tolerant: a JSON object passes through; anything else (clients often
    send a bare filename) becomes {"note": ...} rather than a 400."""
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {"note": str(parsed)[:200]}
    except json.JSONDecodeError:
        return {"note": raw[:200]}


def _inspect_or_wrap(staged, filename: str, sidecar_signature: Optional[str],
                     max_bytes: int):
    """Route the upload through the right inspection path. Returns
    (staged_to_store, inspection, wrapped_path_or_None)."""
    is_bare = (filename.lower().endswith(BARE_BOOSTER_EXTENSIONS)
               and not filename.lower().endswith(".tar.gz"))
    if not is_bare:
        return staged, inspect_mlflow_tar(staged.path), None

    # Bare booster: a sidecar signature is mandatory (D6).
    if not sidecar_signature:
        return staged, ArtifactInspection(ok=False, message=INFER_SIGNATURE_FIX), None
    parsed = parse_sidecar_signature(sidecar_signature)
    if parsed is None:
        return staged, ArtifactInspection(
            ok=False,
            message=('signature must be JSON like {"inputs": [{"name": "age", '
                     '"type": "double"}], "outputs": [{"type": "double"}]}'),
        ), None

    tar_path = wrap_bare_booster(staged.path, filename, parsed)
    with open(tar_path, "rb") as f:
        wrapped = stage_upload(f, max_bytes=max_bytes)
    staged.cleanup()
    inspection = ArtifactInspection(
        ok=True, kind="bare_booster", flavor="xgboost", signature=parsed)
    return wrapped, inspection, tar_path
