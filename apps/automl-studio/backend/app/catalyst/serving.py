"""Deploy a trained studio model to Catalyst Model Serving.

Talks straight to the serving control plane with the studio's
deploy-only key, so all authorization is the platform's own. A deploy is:
ensure served-model → upload the bare XGBoost booster + signature
(control plane wraps + sandbox-validates it) → create or promote the
deployment. Progress is persisted next to the model artifacts as
deployment.json so the results page can resume polling after a reload.
"""

import json
import logging
from pathlib import Path

import httpx

from app.api.envelope import AppError
from app.catalyst.context import CatalystContext
from app.catalyst.schemas import DeploymentInfo, DeployRequest

logger = logging.getLogger(__name__)

UPLOAD_TIMEOUT = 300.0  # sandbox load-check runs inline on upload
REQUEST_TIMEOUT = 30.0
DEPLOYMENT_FILE = "deployment.json"
KEY_NAME = "automl-studio"


def _client(ctx: CatalystContext, timeout: float = REQUEST_TIMEOUT) -> httpx.Client:
    if not ctx.deploy_available:
        raise AppError(
            "DEPLOY_UNAVAILABLE",
            "Deploying needs a studio that's connected to a Foundry project.",
            status_code=503,
        )
    return httpx.Client(
        base_url=f"{ctx.serving_url}/workspaces/{ctx.owner}/projects/{ctx.repo}",
        headers={"X-API-Key": ctx.deploy_key or ""},
        timeout=timeout,
    )


def _detail(response: httpx.Response) -> str:
    try:
        return str(response.json().get("detail", response.text))[:500]
    except Exception:
        return response.text[:500]


def load_deployment(model_dir: Path) -> DeploymentInfo | None:
    path = model_dir / DEPLOYMENT_FILE
    if not path.is_file():
        return None
    return DeploymentInfo.model_validate(json.loads(path.read_text()))


def save_deployment(model_dir: Path, info: DeploymentInfo) -> DeploymentInfo:
    (model_dir / DEPLOYMENT_FILE).write_text(info.model_dump_json(indent=2))
    return info


def start_deploy(
    ctx: CatalystContext,
    request: DeployRequest,
    booster_json: bytes,
    signature: dict,
    description: str,
) -> DeploymentInfo:
    """Register the artifact and kick off the deployment (returns deploying)."""
    try:
        with _client(ctx, timeout=UPLOAD_TIMEOUT) as client:
            created = client.post(
                "/models",
                json={
                    "name": request.name,
                    "slug": request.slug,
                    "description": description,
                },
            )
            if created.status_code not in (201, 409):
                raise AppError(
                    "DEPLOY_FAILED",
                    f"Creating the served model failed: {_detail(created)}",
                    status_code=502,
                )
            uploaded = client.post(
                f"/models/{request.slug}/versions",
                files={
                    "file": (
                        f"{request.slug}.json",
                        booster_json,
                        "application/json",
                    )
                },
                data={
                    "signature": json.dumps(signature),
                    "source": "upload",
                    "source_detail": json.dumps({"tool": "automl-studio"}),
                },
            )
            if uploaded.status_code == 400:
                raise AppError(
                    "ARTIFACT_REJECTED",
                    f"The platform rejected this model: {_detail(uploaded)}",
                    status_code=422,
                )
            if uploaded.status_code != 201:
                raise AppError(
                    "DEPLOY_FAILED",
                    f"Uploading the model failed: {_detail(uploaded)}",
                    status_code=502,
                )
            version = int(uploaded.json()["version"])
            deployed = client.post(
                f"/models/{request.slug}/deployment",
                json={
                    "version": version,
                    "auth_mode": "api_key",
                    "resource_profile": "small",
                },
            )
            if deployed.status_code == 409:
                deployed = client.post(
                    f"/models/{request.slug}/deployment/promote",
                    json={"version": version},
                )
            if deployed.status_code == 429:
                raise AppError(
                    "DEPLOY_QUOTA",
                    "The project is at its model deployment limit — remove "
                    "an old deployment first.",
                    status_code=429,
                )
            if deployed.status_code not in (200, 202):
                raise AppError(
                    "DEPLOY_FAILED",
                    f"Starting the deployment failed: {_detail(deployed)}",
                    status_code=502,
                )
    except httpx.HTTPError as exc:
        logger.error("Serving control plane unreachable: %s", exc)
        raise AppError(
            "DEPLOY_FAILED",
            "Couldn't reach the model serving service.",
            status_code=502,
        ) from exc
    return DeploymentInfo(
        status="deploying", model_slug=request.slug, version=version
    )


def refresh_deployment(ctx: CatalystContext, info: DeploymentInfo) -> DeploymentInfo:
    """Poll serving; on first healthy, mint the endpoint's API key."""
    if info.status != "deploying":
        return info
    try:
        with _client(ctx) as client:
            response = client.get(f"/models/{info.model_slug}/deployment")
            if response.status_code == 404:
                return info.model_copy(
                    update={"status": "failed", "error": "The deployment disappeared."}
                )
            response.raise_for_status()
            deployment = response.json()
            status = deployment.get("status")
            if status in ("deploying", "promoting"):
                return info
            if status != "healthy":
                return info.model_copy(
                    update={
                        "status": "failed",
                        "error": deployment.get("status_message")
                        or "The deployment did not become healthy.",
                    }
                )
            key = client.post(
                f"/models/{info.model_slug}/deployment/keys",
                json={"name": KEY_NAME, "rps_limit": 50},
            )
            raw_key = key.json().get("key") if key.status_code == 201 else None
    except httpx.HTTPError as exc:
        logger.warning("Deployment poll failed (will retry): %s", exc)
        return info
    endpoint = (
        f"{ctx.serving_external_base}/{ctx.owner}/{ctx.repo}/{info.model_slug}"
    )
    return info.model_copy(
        update={"status": "healthy", "endpoint_url": endpoint, "api_key": raw_key}
    )
