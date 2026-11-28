"""Query error envelope (CAT-94, CAT-95 ac-3, CAT-97 ac-1).

Every failure on the query endpoints returns

    {"detail": "<sanitized human message>", "error_code": "<CODE>"}

``detail`` stays a string (the UI and MCP read it). The full exception is
logged server-side; the client gets the engine's root cause with filesystem
paths, URLs, credentials and stack traces stripped.

Codes: SYNTAX_ERROR, BINDER_ERROR (unknown column/function), CATALOG_ERROR
(table not found), QUERY_ERROR (the query failed while running: casts,
out-of-range, invalid input), POLICY_ERROR (a Shield policy cannot be
applied or the policy engine is unavailable), POLICY_DENIED,
FORBIDDEN_STATEMENT, RATE_LIMITED, TIMEOUT, ENGINE_BUSY, RESOURCE_LIMIT,
INTERNAL_ERROR.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import re
from typing import NoReturn, Optional

import duckdb
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from core.data_policies.enforcement import PolicyApplicationError
from core.data_policies.principal import PolicyEngineUnavailable
from core.sql_guard import ForbiddenStatement, SqlSyntaxError

logger = logging.getLogger(__name__)

MAX_DETAIL_CHARS = 500
INTERNAL_MESSAGE = "Query execution failed due to a server error"
TIMEOUT_MESSAGE = (
    "Query timed out after {seconds:g} seconds. Narrow the query (filters, LIMIT, fewer "
    "columns) or run it on the DataFusion engine (engine=\"datafusion\")."
)


class ResultTooLarge(ValueError):
    """The result exceeds the configured max_result_rows."""


class QueryHTTPException(HTTPException):
    """An HTTPException that also carries a machine-readable error_code."""

    def __init__(self, status_code: int, error_code: str, detail: str,
                 headers: Optional[dict] = None):
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        self.error_code = error_code


# ------------------------------------------------------------- sanitize ----

_SANITIZERS: tuple[tuple[re.Pattern, str], ...] = (
    # Credentials in key=value / key: value form.
    (re.compile(r"(?i)\b([\w.-]*(?:secret|password|passwd|token|access[_-]?key|api[_-]?key|credential)[\w.-]*)"
                r"\s*[=:]\s*(\"[^\"]*\"|'[^']*'|\S+)"), r"\1=<redacted>"),
    # URLs (s3://, https://user:pass@...).
    (re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s'\"]+"), "<url>"),
    # Absolute filesystem paths with at least two segments.
    (re.compile(r"(?<![\w.:/])/(?:[^\s/'\"]+/)+[^\s'\"]*"), "<path>"),
    # Environment-style assignments: UPPER_CASE=value.
    (re.compile(r"\b([A-Z][A-Z0-9_]{2,})=(\S+)"), r"\1=<redacted>"),
)


def sanitize(message: str) -> str:
    """Strip paths, URLs, credentials, env values and stack traces."""
    text = str(message or "")
    if "Traceback (most recent call last)" in text:
        text = text.split("Traceback (most recent call last)")[0]
    text = text.split("\n\n")[0].strip()
    for pattern, replacement in _SANITIZERS:
        text = pattern.sub(replacement, text)
    lines = [line for line in text.splitlines() if not line.lstrip().startswith('File "')]
    text = "\n".join(lines).strip()
    if len(text) > MAX_DETAIL_CHARS:
        text = text[:MAX_DETAIL_CHARS].rstrip() + "..."
    return text or INTERNAL_MESSAGE


# ------------------------------------------------------------- classify ----

_DUCKDB_CODES: tuple[tuple[type, int, str], ...] = (
    (duckdb.ParserException, 400, "SYNTAX_ERROR"),
    (duckdb.BinderException, 400, "BINDER_ERROR"),
    (duckdb.CatalogException, 400, "CATALOG_ERROR"),
    (duckdb.PermissionException, 403, "FORBIDDEN_STATEMENT"),
    (duckdb.InterruptException, 504, "TIMEOUT"),
    (duckdb.OutOfMemoryException, 503, "RESOURCE_LIMIT"),
    (duckdb.ConversionException, 400, "QUERY_ERROR"),
    (duckdb.InvalidInputException, 400, "QUERY_ERROR"),
    (duckdb.OutOfRangeException, 400, "QUERY_ERROR"),
    (duckdb.NotImplementedException, 400, "QUERY_ERROR"),
    (duckdb.TypeMismatchException, 400, "QUERY_ERROR"),
    (duckdb.ConstraintException, 400, "QUERY_ERROR"),
)

_HTTP_STATUS_CODES = {
    400: "QUERY_ERROR", 403: "POLICY_DENIED", 404: "CATALOG_ERROR",
    408: "TIMEOUT", 413: "RESOURCE_LIMIT", 429: "RATE_LIMITED",
    503: "ENGINE_BUSY", 504: "TIMEOUT",
}

def code_for_status(status: int) -> str:
    """Default error_code for an upstream HTTP status (e.g. rust-flight)."""
    return _HTTP_STATUS_CODES.get(status, "INTERNAL_ERROR")


_TABLE_LOAD_RE = re.compile(r"Failed to load table ([\w.]+)")


def _classify_known(exc: BaseException) -> Optional[tuple[int, str, str]]:
    if isinstance(exc, QueryHTTPException):
        return exc.status_code, exc.error_code, str(exc.detail)
    if isinstance(exc, HTTPException):
        return exc.status_code, code_for_status(exc.status_code), str(exc.detail)
    if isinstance(exc, ForbiddenStatement):
        return 400, "FORBIDDEN_STATEMENT", sanitize(str(exc))
    if isinstance(exc, SqlSyntaxError):
        return 400, "SYNTAX_ERROR", sanitize(str(exc))
    if isinstance(exc, PolicyEngineUnavailable):
        return 503, "POLICY_ERROR", str(exc)
    if isinstance(exc, PolicyApplicationError):
        return 400, "POLICY_ERROR", sanitize(str(exc))
    if isinstance(exc, PermissionError):
        return 403, "POLICY_DENIED", sanitize(str(exc))
    if isinstance(exc, ResultTooLarge):
        return 400, "RESOURCE_LIMIT", str(exc)
    if isinstance(exc, (asyncio.TimeoutError, concurrent.futures.TimeoutError, TimeoutError)):
        return 504, "TIMEOUT", "Query timed out"
    return None


def classify(exc: BaseException) -> tuple[int, str, str]:
    """Map an exception to (HTTP status, error_code, sanitized message)."""
    known = _classify_known(exc)
    if known is not None:
        return known
    for exc_type, status, code in _DUCKDB_CODES:
        if isinstance(exc, exc_type):
            return status, code, sanitize(str(exc))
    if isinstance(exc, MemoryError):
        return 503, "RESOURCE_LIMIT", "The query ran out of memory. Narrow it or use engine=\"datafusion\"."
    if isinstance(exc, RuntimeError):
        match = _TABLE_LOAD_RE.search(str(exc))
        if match:
            return 500, "INTERNAL_ERROR", f"Failed to load table {match.group(1)}"
        return 500, "INTERNAL_ERROR", INTERNAL_MESSAGE
    if isinstance(exc, duckdb.Error):
        return 400, "QUERY_ERROR", sanitize(str(exc))
    if isinstance(exc, ValueError):
        return 400, "QUERY_ERROR", sanitize(str(exc))
    return 500, "INTERNAL_ERROR", INTERNAL_MESSAGE


def query_http_error(exc: BaseException, context: str = "query") -> QueryHTTPException:
    """Log ``exc`` in full server-side and return the client-facing exception."""
    status, code, message = classify(exc)
    if not isinstance(exc, HTTPException):
        log = logger.error if status >= 500 else logger.info
        log("%s failed (%s %s): %r", context, status, code, exc)
    headers = getattr(exc, "headers", None)
    return QueryHTTPException(status, code, message, headers=headers)


def raise_query_error(exc: BaseException, context: str = "query") -> NoReturn:
    raise query_http_error(exc, context) from exc


def error_body(status: int, code: str, detail: str) -> dict:
    return {"detail": detail, "error_code": code}


async def query_exception_handler(request: Request, exc: QueryHTTPException) -> JSONResponse:
    """FastAPI handler: render QueryHTTPException as the error envelope."""
    return JSONResponse(
        status_code=exc.status_code,
        content=error_body(exc.status_code, exc.error_code, str(exc.detail)),
        headers=getattr(exc, "headers", None),
    )
