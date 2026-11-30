"""Cost-based engine routing for /query/sql (CAT-261).

DuckDB is excellent for small interactive queries; DataFusion (rust-flight,
scaled and cached per CAT-258/266) is far faster on large scans and joins.
``decide`` picks an engine per query:

* an explicit ``engine`` in the request always wins;
* ``auto`` (the default only when the ``query_auto_routing`` flag is on) sums
  the referenced tables' current snapshot size from the catalog and sends the
  query to DataFusion above ``QUERY_ROUTE_DATAFUSION_MIN_BYTES`` /
  ``_MIN_ROWS``; anything unknown stays on DuckDB.

DataFusion is called with the caller's own credential and the original SQL, so
rust-flight's Shield evaluation applies to the caller (same row filters and
masking) — never a platform identity, and nothing is applied twice.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

import httpx

logger = logging.getLogger(__name__)

ENGINES = ("duckdb", "datafusion", "auto")
AUTO_FLAG = "query_auto_routing"


def _env_int(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
        return value if value > 0 else default
    except ValueError:
        logger.error("Invalid %s; using %d", name, default)
        return default


@dataclass(frozen=True)
class Thresholds:
    datafusion_min_bytes: int
    datafusion_min_rows: int
    duckdb_fallback_max_bytes: int

    @classmethod
    def from_env(cls) -> "Thresholds":
        return cls(
            datafusion_min_bytes=_env_int("QUERY_ROUTE_DATAFUSION_MIN_BYTES", 64 * 1024 * 1024),
            datafusion_min_rows=_env_int("QUERY_ROUTE_DATAFUSION_MIN_ROWS", 10_000_000),
            duckdb_fallback_max_bytes=_env_int("QUERY_ROUTE_DUCKDB_MAX_BYTES", 512 * 1024 * 1024),
        )


@dataclass(frozen=True)
class TableSize:
    rows: int
    bytes: int


@dataclass(frozen=True)
class RouteDecision:
    engine: str  # "duckdb" | "datafusion"
    reason: str  # e.g. "explicit", "default", "auto:size", "auto:small", "auto:unknown"
    est_bytes: Optional[int] = None
    est_rows: Optional[int] = None

    @property
    def is_auto(self) -> bool:
        return self.reason.startswith("auto:")


_FROM_JOIN_TABLE = __import__("re").compile(
    r'\b(?:FROM|JOIN)\s+("?\w+"?\s*\.\s*"?\w+"?\s*\.\s*"?\w+"?)', __import__("re").IGNORECASE
)


def _strip_literals(sql: str) -> str:
    import re

    return re.sub(r"--[^\n]*|/\*.*?\*/|'(?:[^']|'')*'", " ", sql, flags=re.DOTALL)


def referenced_tables(sql: str) -> list[str]:
    """Fully qualified ``catalog.namespace.table`` names referenced by ``sql``.

    Uses DuckDB's own parser (the dialect the query would run in); CTE names
    are excluded by it. Unparseable SQL yields [] so the engine reports it.
    """
    import duckdb

    try:
        raw = duckdb.get_table_names(sql, qualified=True)
    except Exception:  # noqa: BLE001 — e.g. JOIN ... USING needs binding; estimate by regex
        raw = {m.group(1) for m in _FROM_JOIN_TABLE.finditer(_strip_literals(sql))}
    names: list[str] = []
    for entry in raw:
        name = entry.split(" AS ")[0].replace('"', "").replace(" ", "").strip().lower()
        if name.count(".") == 2 and name not in names:
            names.append(name)
    return sorted(names)


def table_size(catalog, table_id: str) -> Optional[TableSize]:
    """Current-snapshot rows/bytes from the Iceberg summary (None if unknown)."""
    try:
        snapshot = catalog.get_table(table_id, use_cache=True).current_snapshot()
    except Exception as exc:  # noqa: BLE001
        logger.debug("No size for %s: %s", table_id, exc)
        return None
    if snapshot is None:
        return TableSize(0, 0)
    summary = snapshot.summary
    get = summary.get if hasattr(summary, "get") else (lambda k, d=None: summary.additional_properties.get(k, d))
    try:
        return TableSize(int(get("total-records", 0) or 0), int(get("total-files-size", 0) or 0))
    except (TypeError, ValueError):
        return None


def decide(
    requested: Optional[str],
    sql: str,
    auto_enabled: bool,
    size_of: Callable[[str], Optional[TableSize]],
    thresholds: Thresholds,
) -> RouteDecision:
    if requested in ("duckdb", "datafusion"):
        return RouteDecision(requested, "explicit")
    if requested != "auto" and not auto_enabled:
        return RouteDecision("duckdb", "default")
    tables = referenced_tables(sql)
    if not tables:
        return RouteDecision("duckdb", "auto:no-tables")
    sizes = [size_of(t) for t in tables]
    if any(s is None for s in sizes):
        return RouteDecision("duckdb", "auto:unknown")
    rows = sum(s.rows for s in sizes)
    size = sum(s.bytes for s in sizes)
    if size >= thresholds.datafusion_min_bytes or rows >= thresholds.datafusion_min_rows:
        return RouteDecision("datafusion", "auto:size", size, rows)
    return RouteDecision("duckdb", "auto:small", size, rows)


def may_fall_back(decision: RouteDecision, status: int, thresholds: Thresholds) -> bool:
    """Retry an auto-routed DataFusion failure on DuckDB only when it is safe.

    Never for explicit requests, never for auth/policy/rate-limit outcomes, and
    never for queries big enough to endanger DuckDB (that is why they were
    routed away in the first place).
    """
    if not decision.is_auto or decision.engine != "datafusion":
        return False
    if status in (401, 403, 429):
        return False
    return (decision.est_bytes or 0) <= thresholds.duckdb_fallback_max_bytes


class DataFusionError(Exception):
    def __init__(
        self, status: int, detail: str, retry_after: Optional[str] = None,
        error_code: Optional[str] = None,
    ):
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.retry_after = retry_after
        self.error_code = error_code


_FORWARD_HEADERS = ("authorization", "x-api-key")

# CAT-256: proof to rust-flight that the API already rate-limited this query.
ADMISSION_HEADER = "X-Catalyst-Query-Admitted"
ADMISSION_SECRET_ENV = "QUERY_ADMISSION_SECRET"


def admission_header_value(
    principal_id: Optional[str], secret: Optional[str], now: Optional[float] = None
) -> Optional[str]:
    """``<unix_ts>.<hex hmac-sha256(secret, principal_id + "." + unix_ts)>``.

    ``None`` when there is no secret or no principal, in which case rust-flight
    applies its own per-principal limit.
    """
    if not secret or not principal_id:
        return None
    ts = int(time.time() if now is None else now)
    mac = hmac.new(secret.encode(), f"{principal_id}.{ts}".encode(), hashlib.sha256).hexdigest()
    return f"{ts}.{mac}"


class DataFusionClient:
    """Calls rust-flight's HTTP /query with the caller's credential."""

    def __init__(self, base_url: Optional[str] = None, transport: Optional[httpx.AsyncBaseTransport] = None):
        self.base_url = (base_url or os.getenv("FLIGHT_HTTP_URL", "http://flight-rust:8817")).rstrip("/")
        self._transport = transport
        self._client: Optional[httpx.AsyncClient] = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(float(os.getenv("DATAFUSION_ROUTE_TIMEOUT", "125")), connect=5.0),
                # Per-request connections so the flight-rust Service balances each
                # query across replicas (pooled connections pin to one pod).
                limits=httpx.Limits(max_keepalive_connections=0),
                transport=self._transport,
            )
        return self._client

    async def query(
        self,
        sql: str,
        headers: dict[str, str],
        max_rows: Optional[int] = None,
        principal_id: Optional[str] = None,
    ) -> dict[str, Any]:
        forward = {k: v for k, v in headers.items() if k.lower() in _FORWARD_HEADERS}
        admitted = admission_header_value(principal_id, os.getenv(ADMISSION_SECRET_ENV))
        if admitted:
            forward[ADMISSION_HEADER] = admitted
        body: dict[str, Any] = {"sql": sql}
        if max_rows:
            body["max_rows"] = max_rows
        started = time.monotonic()
        try:
            response = await self._http().post("/query", json=body, headers=forward)
        except httpx.HTTPError as exc:
            raise DataFusionError(503, f"DataFusion engine unreachable: {exc.__class__.__name__}") from exc
        if response.status_code != 200:
            error_code = None
            try:
                error_body = response.json()
                detail = error_body.get("detail") or error_body.get("error") or response.text
                error_code = error_body.get("error_code")
            except (ValueError, AttributeError):
                detail = response.text
            raise DataFusionError(
                response.status_code, str(detail)[:500], response.headers.get("retry-after"),
                error_code=error_code if isinstance(error_code, str) else None,
            )
        payload = response.json()
        return {
            "schema": payload.get("schema", []),
            "data": payload.get("data", {}),
            "row_count": payload.get("row_count", 0),
            "execution_time_ms": payload.get("execution_time_ms", round((time.monotonic() - started) * 1000, 2)),
            "truncated": payload.get("truncated", False),
        }


_ROUTE_COUNTER = None


def record_route(engine: str, reason: str) -> None:
    """Prometheus counter of routing outcomes (best effort)."""
    global _ROUTE_COUNTER
    try:
        if _ROUTE_COUNTER is None:
            from prometheus_client import Counter

            _ROUTE_COUNTER = Counter(
                "catalyst_query_engine_routes_total",
                "Queries per engine and routing reason (CAT-261)",
                ["engine", "reason"],
            )
        _ROUTE_COUNTER.labels(engine=engine, reason=reason).inc()
    except Exception as exc:  # noqa: BLE001 — metrics must never fail a query
        logger.debug("route metric failed: %s", exc)
