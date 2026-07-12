"""Spec-shaped error envelopes for the Iceberg REST Catalog routes.

The Iceberg REST spec requires every error body to be a top-level
{"error": {"message", "type", "code"}} object, but FastAPI's default
handlers wrap HTTPException detail as {"detail": ...}. The handlers here
unwrap that for /v1/* paths only — the rest of the Catalyst API keeps
FastAPI's default shape for the UI (spec "July Iceberg improvements",
decision Q1).
"""

import logging

from fastapi import FastAPI, Request
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from models.iceberg_rest import IcebergErrorResponse

logger = logging.getLogger(__name__)

ICEBERG_PATH_PREFIX = "/v1/"

# Iceberg exception type used when a route raised a plain-detail
# HTTPException instead of a pre-built spec envelope.
DEFAULT_ERROR_TYPES = {
    400: "BadRequestException",
    401: "UnauthorizedException",
    403: "ForbiddenException",
    404: "NotFoundException",
    405: "MethodNotAllowedException",
    406: "NotAcceptableException",
    409: "ConflictException",
    419: "AuthenticationTimeoutException",
    500: "InternalServerError",
    501: "NotImplementedException",
    503: "ServiceUnavailableException",
}
FALLBACK_ERROR_TYPE = "RESTException"


def _is_iceberg_path(request: Request) -> bool:
    return request.url.path.startswith(ICEBERG_PATH_PREFIX)


def _spec_error_body(code: int, error_type: str, message: str) -> dict:
    """Build and validate a spec-shaped error envelope."""
    envelope = IcebergErrorResponse(
        error={"message": message, "type": error_type, "code": code}
    )
    return envelope.model_dump()


async def _iceberg_http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    """Emit spec-shaped errors on /v1/*; defer to FastAPI elsewhere."""
    if not _is_iceberg_path(request):
        return await http_exception_handler(request, exc)

    detail = exc.detail
    if isinstance(detail, dict) and "error" in detail:
        body = IcebergErrorResponse(**detail).model_dump()
    else:
        error_type = DEFAULT_ERROR_TYPES.get(exc.status_code, FALLBACK_ERROR_TYPE)
        body = _spec_error_body(exc.status_code, error_type, str(detail))

    return JSONResponse(
        status_code=exc.status_code,
        content=body,
        headers=getattr(exc, "headers", None),
    )


async def _iceberg_validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Map Pydantic 422s on /v1/* to spec-shaped 400 BadRequestException."""
    if not _is_iceberg_path(request):
        return await request_validation_exception_handler(request, exc)

    issues = "; ".join(
        f"{'.'.join(str(loc) for loc in err.get('loc', []))}: "
        f"{err.get('msg', 'invalid')}"
        for err in exc.errors()
    )
    logger.info(f"Iceberg REST validation error on {request.url.path}: {issues}")
    body = _spec_error_body(400, "BadRequestException", f"Invalid request: {issues}")
    return JSONResponse(status_code=400, content=body)


def register_error_handlers(app: FastAPI) -> None:
    """Register the path-scoped Iceberg REST error handlers on the app."""
    app.add_exception_handler(StarletteHTTPException, _iceberg_http_exception_handler)
    app.add_exception_handler(
        RequestValidationError, _iceberg_validation_exception_handler
    )
