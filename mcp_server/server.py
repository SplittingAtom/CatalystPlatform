"""FastMCP server definition: proxy tools over the REST API, including the
Feature Store agent surface (list_entities, search_features,
get_feature_view, build_training_set, get_entity_features),
query_sql_readonly and query_event_log.

Every tool proxies an existing REST endpoint, forwarding the caller's
``X-API-Key`` / ``Authorization`` headers. No authorization decisions
live here — the API middleware makes them on every proxied request. The
one exception is the read-only SQL tools, which also refuse non-SELECT SQL
locally (fail closed) before proxying with ``read_only=true`` (CAT-214).
"""

from __future__ import annotations

import os
from typing import Any, Optional

import httpx
from mcp.server.mcpserver import Context, MCPServer
from mcp.types import ToolAnnotations

from core.sql_guard import ReadOnlyViolation, require_single_select

# Tool annotations (MCP spec hints). Catalyst Agents' approval pipeline (spec
# fc2ee8af D9) reads these from tools/list: read-only tools run without a
# prompt in ask-on-write mode; everything else asks. query_sql can write the
# shared lake, so it is NOT read-only (DDL/DML through it always asks);
# query_sql_readonly is, because both this server and the API refuse
# anything but a single SELECT and the engine runs it sandboxed.
_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
_LAKE_SQL = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
_ADDITIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
from mcp.server.transport_security import TransportSecuritySettings

# The API this server proxies to. In-process mounting targets localhost;
# a standalone Deployment points this at the api service.
API_BASE_URL = os.getenv("MCP_PROXY_BASE_URL", "http://127.0.0.1:8000")
PROXY_TIMEOUT_SECONDS = float(os.getenv("MCP_PROXY_TIMEOUT_SECONDS", "120"))

# Headers forwarded verbatim from the MCP request to the REST API.
FORWARDED_HEADERS = ("x-api-key", "authorization")


def _transport_security() -> TransportSecuritySettings:
    """Host-header policy for the streamable-HTTP transport.

    The SDK's DNS-rebinding protection defaults to localhost-only, which
    would 421 requests arriving through Traefik with the real ingress
    host. MCP_ALLOWED_HOSTS (comma-separated) enables strict validation;
    unset, protection is disabled — the server binds in-cluster behind
    the ingress and every tool call is re-authenticated by the API.
    """
    allowed = [
        h.strip()
        for h in os.getenv("MCP_ALLOWED_HOSTS", "").split(",")
        if h.strip()
    ]
    if allowed:
        return TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed,
        )
    return TransportSecuritySettings(enable_dns_rebinding_protection=False)


def _forward_headers(ctx: Context) -> dict[str, str]:
    """Extract the caller's credential headers from the MCP HTTP request."""
    headers: dict[str, str] = {}
    try:
        request = ctx.request_context.request
    except ValueError:
        request = None
    if request is None:
        return headers
    for name in FORWARDED_HEADERS:
        value = request.headers.get(name)
        if value:
            headers[name] = value
    return headers


async def _proxy(
    ctx: Context,
    method: str,
    path: str,
    *,
    params: Optional[dict[str, Any]] = None,
    json_body: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Forward one request to the REST API and return its JSON body.

    API errors come back as structured results (not exceptions) so
    agents see the status code and detail instead of a generic failure.
    """
    async with httpx.AsyncClient(
        base_url=API_BASE_URL, timeout=PROXY_TIMEOUT_SECONDS
    ) as client:
        response = await client.request(
            method,
            path,
            params=params,
            json=json_body,
            headers=_forward_headers(ctx),
        )

    try:
        body = response.json()
    except ValueError:
        body = {"raw": response.text[:2000]}

    if response.status_code >= 400:
        detail = body.get("detail", body) if isinstance(body, dict) else body
        return {
            "error": True,
            "status_code": response.status_code,
            "detail": detail,
        }
    return body if isinstance(body, dict) else {"result": body}


def build_mcp() -> MCPServer:
    """Build the MCPServer instance with all Catalyst tools registered.

    mcp 2.x moved the transport-specific settings (stateless_http,
    transport_security, path) off the server constructor and onto
    streamable_http_app() — see mcp_server/asgi.py.
    """
    mcp = MCPServer(
        "catalyst",
        instructions=(
            "Catalyst AI Datalake. Authenticate every call by sending your "
            "X-API-Key (or Authorization bearer) header on the MCP HTTP "
            "connection; your key's permissions bound what each tool can "
            "touch. Table identifiers are catalog.namespace.table."
        ),
    )

    # -- eventing ----------------------------------------------------------

    @mcp.tool(annotations=_READ_ONLY)
    async def list_streams(ctx: Context) -> dict[str, Any]:
        """List Event Hub streams with retention policy and current length."""
        return await _proxy(ctx, "GET", "/event-hub/streams")

    @mcp.tool(annotations=_READ_ONLY)
    async def poll_events(
        ctx: Context,
        stream: str,
        cursor: str = "0",
        event_type: Optional[str] = None,
        limit: int = 100,
        subject_type: Optional[str] = None,
        subject_identifier: Optional[str] = None,
        subject_catalog: Optional[str] = None,
        subject_namespace: Optional[str] = None,
    ) -> dict[str, Any]:
        """Poll events from a stream with cursor pagination.

        Pass the returned ``cursor`` back on the next call to advance.
        ``subject_*`` are fnmatch-style globs evaluated server-side
        (e.g. subject_catalog="baseball", subject_identifier="reports.*").
        Use stream "events:all" for the unified firehose (requires read
        access to every stream).
        """
        params: dict[str, Any] = {"cursor": cursor, "limit": limit}
        for key, value in (
            ("event_type", event_type),
            ("subject_type", subject_type),
            ("subject_identifier", subject_identifier),
            ("subject_catalog", subject_catalog),
            ("subject_namespace", subject_namespace),
        ):
            if value:
                params[key] = value
        return await _proxy(
            ctx, "GET", f"/event-hub/streams/{stream}/events", params=params
        )

    @mcp.tool(annotations=_ADDITIVE)
    async def read_group(
        ctx: Context,
        stream: str,
        group: str,
        consumer: str = "default",
        count: int = 10,
    ) -> dict[str, Any]:
        """Read new entries from a consumer group (durable delivery).

        Poll-only: returns immediately, possibly with zero events. Each
        entry is delivered to exactly one consumer in the group; call
        ack_group after processing. Provision the group first with a
        consumer_group subscription (POST /event-hub/subscriptions).
        """
        return await _proxy(
            ctx,
            "POST",
            f"/event-hub/streams/{stream}/groups/{group}/read",
            params={"consumer": consumer, "count": count},
        )

    @mcp.tool(annotations=_ADDITIVE)
    async def ack_group(
        ctx: Context,
        stream: str,
        group: str,
        entry_ids: list[str],
    ) -> dict[str, Any]:
        """Acknowledge processed entries in a consumer group."""
        return await _proxy(
            ctx,
            "POST",
            f"/event-hub/streams/{stream}/groups/{group}/ack",
            json_body={"entry_ids": entry_ids},
        )

    @mcp.tool(annotations=_ADDITIVE)
    async def subscribe_webhook(
        ctx: Context,
        streams: list[str],
        webhook_url: str,
        event_types: Optional[list[str]] = None,
        filters: Optional[dict[str, str]] = None,
        webhook_secret: Optional[str] = None,
    ) -> dict[str, Any]:
        """Subscribe a webhook to Event Hub streams.

        ``filters`` are fnmatch globs on the event subject; allowed keys:
        subject_type, subject_identifier, subject_catalog,
        subject_namespace.
        """
        body: dict[str, Any] = {
            "delivery": "webhook",
            "streams": streams,
            "webhook_url": webhook_url,
            "filters": filters or {},
        }
        if event_types:
            body["event_types"] = event_types
        if webhook_secret:
            body["webhook_secret"] = webhook_secret
        return await _proxy(ctx, "POST", "/event-hub/subscriptions", json_body=body)

    # -- discovery -----------------------------------------------------------

    @mcp.tool(annotations=_READ_ONLY)
    async def list_namespaces(ctx: Context) -> dict[str, Any]:
        """List all namespaces in the lake (catalog.namespace, with tier)."""
        return await _proxy(ctx, "GET", "/namespaces")

    @mcp.tool(annotations=_READ_ONLY)
    async def list_tables(ctx: Context) -> dict[str, Any]:
        """List all tables across all namespaces."""
        return await _proxy(ctx, "GET", "/tables")

    @mcp.tool(annotations=_READ_ONLY)
    async def describe_table(
        ctx: Context, namespace: str, table_name: str
    ) -> dict[str, Any]:
        """Get a table's schema. namespace is catalog.namespace (e.g. baseball.mlb)."""
        return await _proxy(
            ctx, "GET", f"/tables/{namespace}/{table_name}/schema"
        )

    # -- feature store (spec 3f95f4fa P3, CAT-144) ---------------------------

    @mcp.tool(annotations=_READ_ONLY)
    async def list_entities(ctx: Context) -> dict[str, Any]:
        """List feature-store entities (named join keys with key columns).

        Entities anchor feature views and agent context — start here to
        learn what the lake knows about (customers, players, locations…).
        """
        return await _proxy(ctx, "GET", "/features/entities")

    @mcp.tool(annotations=_READ_ONLY)
    async def search_features(ctx: Context, text: str) -> dict[str, Any]:
        """Search feature views by name, description, entity, column, or tag.

        Answers "what do we know about churn signals?" — returns matching
        views with their entity, table, event-time column, and TTL.
        """
        return await _proxy(ctx, "GET", "/features/search", params={"q": text})

    @mcp.tool(annotations=_READ_ONLY)
    async def get_feature_view(ctx: Context, name: str) -> dict[str, Any]:
        """Read one feature view's contract: entity, key columns, feature
        columns, TTL, and freshness (max event time from column stats)."""
        return await _proxy(
            ctx,
            "GET",
            f"/features/views/{name}",
            params={"include_freshness": "true"},
        )

    @mcp.tool(annotations=_ADDITIVE)
    async def build_training_set(
        ctx: Context,
        name: str,
        spine_sql: str,
        timestamp_column: str,
        views: list[str],
        output_namespace: str,
        output_table: str,
    ) -> dict[str, Any]:
        """Build a point-in-time-correct training dataset (async).

        ``spine_sql`` must produce the entity key columns plus
        ``timestamp_column``; each feature view is ASOF-joined as of every
        spine row's own timestamp, TTL-masked, and every source table is
        pinned to its current Iceberg snapshot for exact reproducibility.
        Output lands as the Iceberg table output_namespace.output_table
        (namespace is catalog.namespace). Returns the dataset record —
        poll get_training_dataset until status is 'ready' or 'failed'.
        """
        return await _proxy(ctx, "POST", "/features/training-datasets", json_body={
            "name": name,
            "spine": {
                "type": "sql",
                "sql": spine_sql,
                "timestamp_column": timestamp_column,
            },
            "feature_views": [{"view": view} for view in views],
            "output": {
                "type": "iceberg",
                "namespace": output_namespace,
                "table": output_table,
            },
        })

    @mcp.tool(annotations=_READ_ONLY)
    async def get_training_dataset(ctx: Context, dataset_id: str) -> dict[str, Any]:
        """Poll a training-dataset build: status, row count, snapshot pins
        with liveness, error message, and the generated SQL."""
        return await _proxy(ctx, "GET", f"/features/training-datasets/{dataset_id}")

    @mcp.tool(annotations=_READ_ONLY)
    async def get_entity_features(
        ctx: Context, entity: str, keys: dict[str, Any]
    ) -> dict[str, Any]:
        """Latest known feature values for one entity key tuple.

        The agent-context read: for e.g. entity="customer",
        keys={"customer_id": 123}, returns every view's latest values with
        timestamps; values staler than a view's TTL come back null
        (feature missing), never silently stale.
        """
        return await _proxy(
            ctx, "POST", f"/features/entities/{entity}/context",
            json_body={"keys": keys},
        )

    # -- query ----------------------------------------------------------------

    async def _read_only_sql(ctx: Context, sql: str) -> dict[str, Any]:
        # Checked here as well as by the API: an API that predates the
        # read_only flag would ignore it, so never rely on it alone.
        try:
            require_single_select(sql)
        except ReadOnlyViolation as exc:
            return {"error": True, "status_code": 400, "detail": str(exc)}
        return await _proxy(
            ctx, "POST", "/query/sql", json_body={"sql": sql, "read_only": True}
        )

    @mcp.tool(annotations=_LAKE_SQL)
    async def query_sql(ctx: Context, sql: str) -> dict[str, Any]:
        """Execute SQL against the lake (DuckDB dialect).

        Reference tables as catalog.namespace.table. Results are
        columnar: {"schema": [...], "data": {col: [values]}, "row_count": n}.
        """
        return await _proxy(ctx, "POST", "/query/sql", json_body={"sql": sql})

    @mcp.tool(annotations=_READ_ONLY)
    async def query_sql_readonly(ctx: Context, sql: str) -> dict[str, Any]:
        """Run a read-only SELECT against the lake (DuckDB dialect).

        Accepts exactly one SELECT statement (WITH ... SELECT, UNION,
        DESCRIBE, SHOW and SUMMARIZE are fine). Anything else (DDL, DML,
        COPY, ATTACH, SET, or several statements) is refused before it runs.
        The query cannot read files or the network. Reference tables as
        catalog.namespace.table. Results are columnar:
        {"schema": [...], "data": {col: [values]}, "row_count": n}.
        Prefer this over query_sql whenever you only need to read.
        """
        return await _read_only_sql(ctx, sql)

    @mcp.tool(annotations=_READ_ONLY)
    async def query_event_log(
        ctx: Context,
        where: Optional[str] = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Query the durable event log (catalyst.system.events) in Iceberg.

        Every platform event lands here: stream, event_type, ts,
        actor_*, subject_*, data (JSON string), module. ``where`` is an
        optional SQL predicate, e.g.
        "stream = 'events:catalog' AND ts > now() - INTERVAL 1 DAY".
        Results are deduplicated on entry_id (the drain is append-only,
        so rare duplicates are possible; this tool already applies
        QUALIFY ROW_NUMBER() OVER (PARTITION BY entry_id ORDER BY
        ingested_at) = 1).
        """
        limit = max(1, min(int(limit), 10_000))
        where_clause = f"WHERE {where} " if where else ""
        sql = (
            "SELECT * FROM catalyst.system.events "
            f"{where_clause}"
            "QUALIFY ROW_NUMBER() OVER (PARTITION BY entry_id ORDER BY ingested_at) = 1 "
            f"ORDER BY ts DESC LIMIT {limit}"
        )
        return await _read_only_sql(ctx, sql)

    # -- agent topics -----------------------------------------------------------

    @mcp.tool(annotations=_ADDITIVE)
    async def publish_message(
        ctx: Context,
        topic: str,
        data: dict[str, Any],
        stream: str = "agents:messages",
        event_type: str = "agent.message.posted",
    ) -> dict[str, Any]:
        """Post a message to an agent topic.

        A topic is a logical channel: the message is published on a
        static agents:* stream with subject.identifier = topic. Other
        agents subscribe with a consumer_group subscription filtered on
        subject_identifier (globs work: "reports.*"). Use
        stream="agents:tasks" with event_type="agent.task.created" for
        work queues; results go to agents:results with the same
        correlation semantics. Topic traffic also lands in
        catalyst.system.events, so conversations are SQL-queryable.
        """
        return await _proxy(ctx, "POST", "/event-hub/publish", json_body={
            "stream": stream,
            "event_type": event_type,
            "source": "mcp",
            "subject_type": "topic",
            "subject_identifier": topic,
            "data": data,
        })

    return mcp
