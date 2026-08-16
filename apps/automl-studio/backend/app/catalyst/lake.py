"""Read-side client for the Catalyst Data Lake / Feature Store.

Lists feature views and ready training datasets, and materializes either
one as a pandas DataFrame via the lake's SQL endpoint (columnar envelope).
All requests authenticate with the pod's user-bound X-API-Key, so Shield
policies and GBAC apply exactly as they would for the user in a notebook.
"""

import logging

import httpx
import pandas as pd

from app.api.envelope import AppError
from app.catalyst.context import CatalystContext
from app.catalyst.schemas import FeatureSource

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT = 30.0
QUERY_TIMEOUT = 120.0
MAX_IMPORT_ROWS = 200_000

_UNAVAILABLE = AppError(
    "FEATURE_STORE_UNAVAILABLE",
    "This studio isn't connected to a Catalyst Data Lake.",
    status_code=503,
)

_IDENT_OK = str.isidentifier


def _client(ctx: CatalystContext, timeout: float = REQUEST_TIMEOUT) -> httpx.Client:
    if not ctx.lake_available:
        raise _UNAVAILABLE
    return httpx.Client(
        base_url=ctx.api_url or "",
        headers={"X-API-Key": ctx.api_key or ""},
        timeout=timeout,
    )


def _get(ctx: CatalystContext, path: str, params: dict | None = None) -> dict:
    try:
        with _client(ctx) as client:
            response = client.get(path, params=params)
            response.raise_for_status()
            return response.json()
    except httpx.HTTPStatusError as exc:
        logger.error("Lake GET %s failed: %s — %s", path, exc, exc.response.text[:500])
        raise AppError(
            "FEATURE_STORE_ERROR",
            "The feature store request failed. Try again in a moment.",
            status_code=502,
        ) from exc
    except httpx.HTTPError as exc:
        logger.error("Lake GET %s unreachable: %s", path, exc)
        raise AppError(
            "FEATURE_STORE_UNREACHABLE",
            "Couldn't reach the Catalyst Data Lake.",
            status_code=502,
        ) from exc


def list_feature_sources(ctx: CatalystContext) -> tuple[FeatureSource, ...]:
    """Feature views plus ready training datasets, newest first."""
    views = _get(ctx, "/features/views").get("views", [])
    sources = [
        FeatureSource(
            id=f"view:{v['name']}",
            kind="feature_view",
            name=v["name"],
            entity=v.get("entity"),
            table=f"{v['table']['namespace']}.{v['table']['name']}",
            columns=tuple(v.get("feature_column_names", ())),
            description=v.get("description"),
        )
        for v in views
        if v.get("table")
    ]
    datasets = _get(ctx, "/features/training-datasets", {"status": "ready"}).get(
        "datasets", []
    )
    sources.extend(
        FeatureSource(
            id=f"dataset:{d['id']}",
            kind="training_dataset",
            name=d["name"],
            entity=None,
            table=f"{d['output']['namespace']}.{d['output']['table']}",
            columns=(),
            description=f"Point-in-time training dataset ({d.get('row_count') or '?'} rows)",
        )
        for d in datasets
        if d.get("output")
    )
    return tuple(sources)


def _find_source(ctx: CatalystContext, source_id: str) -> FeatureSource:
    source = next(
        (s for s in list_feature_sources(ctx) if s.id == source_id), None
    )
    if source is None:
        raise AppError(
            "FEATURE_SOURCE_NOT_FOUND",
            "That feature view or dataset doesn't exist anymore.",
            status_code=404,
        )
    return source


def fetch_source_dataframe(
    ctx: CatalystContext, source_id: str
) -> tuple[FeatureSource, pd.DataFrame]:
    """Materialize a feature source as a DataFrame via /query/sql."""
    source = _find_source(ctx, source_id)
    parts = source.table.split(".")
    if len(parts) != 3 or not all(_IDENT_OK(p) for p in parts):
        raise AppError(
            "FEATURE_SOURCE_INVALID",
            "That source's table identifier looks invalid.",
            status_code=422,
        )
    if source.kind == "feature_view" and source.columns:
        bad = [c for c in source.columns if not _IDENT_OK(c)]
        if bad:
            raise AppError(
                "FEATURE_SOURCE_INVALID",
                "That feature view has column names the studio can't query.",
                status_code=422,
            )
        select = ", ".join(source.columns)
    else:
        select = "*"
    sql = f"SELECT {select} FROM {source.table} LIMIT {MAX_IMPORT_ROWS}"  # noqa: S608
    try:
        with _client(ctx, timeout=QUERY_TIMEOUT) as client:
            response = client.post("/query/sql", json={"sql": sql})
            response.raise_for_status()
            body = response.json()
    except httpx.HTTPError as exc:
        logger.error("Lake query for %s failed: %s", source.table, exc)
        raise AppError(
            "FEATURE_IMPORT_FAILED",
            "Reading the data from the lake failed. Try again in a moment.",
            status_code=502,
        ) from exc
    data = body.get("data") or {}
    df = pd.DataFrame(data)
    if df.empty:
        raise AppError(
            "FEATURE_SOURCE_EMPTY",
            "That source has no rows to train on.",
            status_code=422,
        )
    return source, df
