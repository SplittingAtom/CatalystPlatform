"""catalyst-serving-router — the Model Serving data plane (spec fb278c86).

Standalone, stateless, horizontally scalable. Runs from the shared api image:

    uvicorn services.serving.router.main:app

Owns ALL inference auth (no Traefik forward-auth): deployment-scoped csk_*
API keys (hashed comparison), public mode, per-key RPS, request IDs, the
JSON-records ⇄ V2 translation with column-level 400s, and raw /v2/*
passthrough. Config/keys come from the control plane via a short-TTL cache
invalidated by serving.* events. The Iceberg inference-log writer (phase 2)
hooks the same request path.
"""

from __future__ import annotations

import hashlib
import logging
import os
import time
import uuid
from typing import Optional

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from services.serving.router.limits import RateLimiter
from services.serving.router.state import ConfigCache, resolve_deployment
from services.serving.router.use_log import UseLog
from services.serving.router.translate import (TranslationError, openapi_for,
                                               records_to_v2,
                                               v2_to_predictions)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

CONTROL_PLANE_URL = os.getenv("SERVING_SERVICE_URL", "http://serving:8000")
INTERNAL_TOKEN = os.getenv("SERVING_INTERNAL_TOKEN", "")
VALKEY_HOST = os.getenv("VALKEY_HOST", "valkey")
VALKEY_PORT = int(os.getenv("VALKEY_PORT", "6379"))
EVENTS_DB = int(os.getenv("EVENT_HUB_VALKEY_DB", "1"))

_LAST_USED_FLUSH_SECONDS = 60

try:
    from prometheus_client import (CONTENT_TYPE_LATEST, Counter, Histogram,
                                   generate_latest)
    REQUESTS = Counter(
        "serving_router_requests_total", "Inference requests",
        ["workspace", "project", "model", "status"])
    LATENCY = Histogram(
        "serving_router_latency_seconds", "Inference latency",
        ["workspace", "project", "model"])
    AUTH_FAILURES = Counter(
        "serving_router_auth_failures_total", "Auth failures", ["reason"])
    RATE_LIMITED = Counter(
        "serving_router_rate_limited_total", "429s", ["cause"])
    LOG_DROPS = Counter(
        "serving_router_log_drops_total", "Inference-log records dropped")
    _METRICS = True
except Exception:  # pragma: no cover - prometheus_client is in the image
    _METRICS = False


app = FastAPI(title="Catalyst Serving Router", docs_url=None, redoc_url=None,
              openapi_url=None)
app.state.cache = ConfigCache(
    control_plane_url=CONTROL_PLANE_URL, internal_token=INTERNAL_TOKEN)
app.state.limiter = RateLimiter(
    valkey_host=VALKEY_HOST, valkey_port=VALKEY_PORT)
app.state.used_keys = set()
app.state.use = UseLog()

from services.serving.router.inference_log_client import InferenceLogClient  # noqa: E402

app.state.inference_log = InferenceLogClient(
    control_plane_url=CONTROL_PLANE_URL, internal_token=INTERNAL_TOKEN,
    on_drop=lambda n: LOG_DROPS.inc(n) if _METRICS else None)


@app.on_event("startup")
async def _startup() -> None:
    app.state.cache.start_event_listener(
        valkey_host=VALKEY_HOST, valkey_port=VALKEY_PORT, valkey_db=EVENTS_DB)
    app.state.inference_log.start()

    import asyncio

    async def flush_last_used() -> None:
        while True:
            await asyncio.sleep(_LAST_USED_FLUSH_SECONDS)
            await app.state.use.report(CONTROL_PLANE_URL, INTERNAL_TOKEN)
            used, app.state.used_keys = app.state.used_keys, set()
            if not used:
                continue
            try:
                async with httpx.AsyncClient(timeout=10) as client:
                    await client.post(
                        f"{CONTROL_PLANE_URL}/internal/serving/keys/last-used",
                        json={"key_ids": sorted(used)},
                        headers={"X-Internal-Token": INTERNAL_TOKEN})
            except Exception as e:
                logger.warning("last-used flush failed: %s", e)

    app.state._flush_task = asyncio.create_task(flush_last_used())


def _external(request: Request) -> bool:
    """True when the request arrived through the edge (Traefik stamps
    X-Forwarded-Host). Operator surfaces are in-cluster only."""
    return bool(request.headers.get("x-forwarded-host"))


@app.on_event("shutdown")
async def _shutdown() -> None:
    await app.state.use.report(CONTROL_PLANE_URL, INTERNAL_TOKEN)


@app.get("/healthz")
async def healthz(request: Request):
    if _external(request):
        return JSONResponse(status_code=404, content={"detail": "not found"})
    return {"status": "ok", "service": "serving-router"}


@app.get("/metrics")
async def metrics(request: Request):
    if _external(request) or not _METRICS:
        return JSONResponse(status_code=404, content={"detail": "not found"})
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def _error(status: int, detail: str, request_id: str, **headers: str) -> JSONResponse:
    return JSONResponse(
        status_code=status, content={"detail": detail, "request_id": request_id},
        headers={"X-Request-Id": request_id, **headers})


def _is_private(deployment: dict) -> bool:
    """Whether only the owner may call this deployment (CAT-391).

    Only the exact value ``workspace`` is open to the Workspace: ``private``,
    an empty value and a value this router does not know are all private. A
    snapshot with no ``access`` field at all comes from a control plane older
    than the setting, where no deployment can be private."""
    return deployment.get("access", "workspace") != "workspace"


def _owned_by(deployment: dict, principal_id) -> bool:
    """True only when both ids are known and equal. A private deployment with
    no recorded owner answers nobody."""
    owner = str(deployment.get("owner_id") or "")
    return bool(owner) and str(principal_id or "") == owner


def _not_owner(request_id: str) -> JSONResponse:
    if _METRICS:
        AUTH_FAILURES.labels(reason="private_not_owner").inc()
    return _error(
        403, "this model is private: only its owner can call it, with the "
             "test tool or from a Runtime the owner owns", request_id)


async def _authenticate(request: Request, deployment: dict, request_id: str,
                        config) -> "tuple[Optional[dict], Optional[JSONResponse]]":
    """Returns (key_info, error). Public deployments pass with no key;
    everything else needs a live csk_ key belonging to THIS deployment.

    A private deployment (CAT-391) adds one condition to every credential:
    it must be the owner's. Nothing passes it without one, public mode
    included."""
    private = _is_private(deployment)
    # Platform test credential (D19): the BFF's test-console route calls with
    # the internal token — keyless in BOTH auth modes, attributed via
    # X-Serving-User, logged source:test. Never reachable from the edge
    # (Traefik strips nothing, but external callers don't hold the token).
    if INTERNAL_TOKEN and request.headers.get("x-internal-token") == INTERNAL_TOKEN:
        # The BFF states which signed-in person is testing. Only a holder of
        # the internal token can state it, so it is trusted here and nowhere
        # else.
        if private and not _owned_by(
                deployment, request.headers.get("x-serving-user-id")):
            return None, _not_owner(request_id)
        return None, None
    if deployment["auth_mode"] == "public" and not private:
        return None, None
    presented = request.headers.get("x-api-key", "")
    if not presented:
        bearer = request.headers.get("authorization", "")
        if bearer.lower().startswith("bearer "):
            presented = bearer[7:].strip()
    if not presented:
        if _METRICS:
            AUTH_FAILURES.labels(reason="missing_key").inc()
        return None, _error(
            401, "missing API key — pass it in the X-API-Key header", request_id)
    digest = hashlib.sha256(presented.encode()).hexdigest()
    # Instance-bound serving tokens (phase 3, D13): workspace-scoped — valid
    # for any deployment in the instance's workspace, attributed as internal.
    token = config.instance_tokens_by_hash.get(digest)
    if token is not None:
        if token["workspace"] != deployment["workspace"]:
            if _METRICS:
                AUTH_FAILURES.labels(reason="token_wrong_workspace").inc()
            return None, _error(
                401, "this serving token is scoped to another workspace", request_id)
        # The token belongs to one Runtime; the Runtime's owner is the caller.
        if private and not _owned_by(deployment, token.get("owner_id")):
            return None, _not_owner(request_id)
        return {"id": token["id"], "rps_limit": 50,
                "kind": "instance_token",
                "principal": f"instance:{token['instance_slug']}"}, None
    key = config.keys_by_hash.get(digest)
    if key is None or key["deployment_id"] != deployment["id"]:
        if _METRICS:
            AUTH_FAILURES.labels(reason="invalid_key").inc()
        return None, _error(401, "invalid API key", request_id)
    # A deployment key is the owner's own credential only if the owner made it.
    if private and not _owned_by(deployment, key.get("created_by")):
        return None, _not_owner(request_id)
    return key, None


def _serving_target(deployment: dict) -> Optional[str]:
    if deployment["status"] in ("healthy", "promoting") and deployment.get("runtime_url"):
        return deployment["runtime_url"]
    return None


async def _resolve(request: Request, workspace: str, project: str, model: str,
                   request_id: str):
    """(deployment, key, error) — shared preamble for every data-plane route."""
    config = await request.app.state.cache.get()
    deployment = resolve_deployment(config, workspace, project, model)
    if deployment is None:
        return None, None, _error(
            404, f"no deployed model at {workspace}/{project}/{model}", request_id)
    key, err = await _authenticate(request, deployment, request_id, config)
    if err is not None:
        return None, None, err
    if key is not None:
        if not await request.app.state.limiter.allow(key["id"], int(key.get("rps_limit") or 0)):
            if _METRICS:
                RATE_LIMITED.labels(cause="per_key_rps").inc()
            return None, None, _error(
                429, "per-key rate limit exceeded", request_id, **{"Retry-After": "1"})
        if key.get("kind") != "instance_token":
            request.app.state.used_keys.add(key["id"])
    request.app.state.use.saw(deployment, key)
    return deployment, key, None


@app.post("/{workspace}/{project}/{model}/infer")
async def infer(request: Request, workspace: str, project: str, model: str,
                proba: bool = False):
    request_id = uuid.uuid4().hex
    started = time.perf_counter()
    deployment, key, err = await _resolve(request, workspace, project, model, request_id)
    if err is not None:
        return err
    target = _serving_target(deployment)
    if target is None:
        return _error(
            503, f"model is not serving (status: {deployment['status']})", request_id)

    try:
        body = await request.json()
    except Exception:
        return _error(400, "request body must be valid JSON", request_id)
    try:
        v2_payload = records_to_v2(
            body, deployment.get("signature"), proba=proba,
            flavor=deployment.get("flavor") or "")
    except TranslationError as e:
        return _error(400, str(e), request_id)

    try:
        async with httpx.AsyncClient(timeout=60) as client:
            upstream = await client.post(
                f"{target}/v2/models/model/infer", json=v2_payload)
    except httpx.HTTPError as e:
        if _METRICS:
            REQUESTS.labels(workspace, project, model, "502").inc()
        return _error(502, f"model pod unreachable: {type(e).__name__}", request_id)

    latency_ms = (time.perf_counter() - started) * 1000
    if upstream.status_code != 200:
        if _METRICS:
            REQUESTS.labels(workspace, project, model, str(upstream.status_code)).inc()
        detail = upstream.text[:300]
        return _error(502, f"model returned {upstream.status_code}: {detail}", request_id)

    try:
        predictions = v2_to_predictions(upstream.json(), len(body))
    except TranslationError as e:
        return _error(502, str(e), request_id)

    if _METRICS:
        REQUESTS.labels(workspace, project, model, "200").inc()
        LATENCY.labels(workspace, project, model).observe(latency_ms / 1000)
    _log_inference(request.app, deployment, request_id=request_id,
                   key_id=(key or {}).get("id"),
                   principal=((key or {}).get("principal")
                              or request.headers.get("x-serving-user", "")),
                   request_body=body, predictions=predictions,
                   latency_ms=latency_ms, status=200,
                   source=_source_of(request))
    return JSONResponse(
        content={
            "predictions": predictions,
            "model_version": f"v{deployment['active_version']}"
                             if deployment.get("active_version") else None,
            "request_id": request_id,
        },
        headers={"X-Request-Id": request_id},
    )


@app.get("/{workspace}/{project}/{model}/health")
async def model_health(request: Request, workspace: str, project: str, model: str):
    request_id = uuid.uuid4().hex
    config = await request.app.state.cache.get()
    deployment = resolve_deployment(config, workspace, project, model)
    if deployment is None:
        return _error(404, "no deployed model at this path", request_id)
    target = _serving_target(deployment)
    healthy = False
    if target is not None:
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                upstream = await client.get(f"{target}/v2/health/ready")
            healthy = upstream.status_code == 200
        except httpx.HTTPError:
            healthy = False
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={"status": "healthy" if healthy else deployment["status"],
                 "model_version": f"v{deployment['active_version']}"
                                  if deployment.get("active_version") else None})


@app.get("/{workspace}/{project}/{model}/docs")
@app.get("/{workspace}/{project}/{model}/openapi.json")
async def model_docs(request: Request, workspace: str, project: str, model: str):
    """OpenAPI from the signature; obeys the deployment's auth mode (D19)."""
    request_id = uuid.uuid4().hex
    deployment, _key, err = await _resolve(request, workspace, project, model, request_id)
    if err is not None:
        return err
    return openapi_for(
        f"{workspace}/{project}/{model}", deployment.get("signature"), model,
        f"v{deployment['active_version']}" if deployment.get("active_version") else None,
        deployment["auth_mode"])


@app.api_route("/{workspace}/{project}/{model}/v2/{v2_path:path}",
               methods=["GET", "POST"])
async def v2_passthrough(request: Request, workspace: str, project: str,
                         model: str, v2_path: str):
    """Raw Open Inference Protocol V2 passthrough (authenticated)."""
    request_id = uuid.uuid4().hex
    deployment, _key, err = await _resolve(request, workspace, project, model, request_id)
    if err is not None:
        return err
    target = _serving_target(deployment)
    if target is None:
        return _error(
            503, f"model is not serving (status: {deployment['status']})", request_id)
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            upstream = await client.request(
                request.method, f"{target}/v2/{v2_path}",
                content=await request.body(),
                headers={"Content-Type": request.headers.get("content-type", "application/json")})
    except httpx.HTTPError as e:
        return _error(502, f"model pod unreachable: {type(e).__name__}", request_id)
    return Response(
        content=upstream.content, status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type"),
        headers={"X-Request-Id": request_id})


def _source_of(request: Request) -> str:
    """external | internal | test — test console calls arrive from the BFF
    under the platform test credential and stamp X-Serving-Source."""
    stamped = request.headers.get("x-serving-source", "")
    if stamped == "test" and request.headers.get("x-internal-token") == INTERNAL_TOKEN:
        return "test"
    return "external" if _external(request) else "internal"


def _log_inference(app_: FastAPI, deployment: dict, **fields) -> None:
    """Inference-log hook (D20): drop-never-block."""
    writer = app_.state.inference_log
    if writer is None:
        return
    try:
        writer.enqueue(deployment=deployment, **fields)
    except Exception:
        if _METRICS:
            LOG_DROPS.inc()
