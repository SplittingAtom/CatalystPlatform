"""FastMCP server definition: nine proxy tools plus query_event_log.

Every tool proxies an existing REST endpoint, forwarding the caller's
``X-API-Key`` / ``Authorization`` headers. No business logic and no
authorization decisions live here — the API middleware makes them on
every proxied request.
"""

from __future__ import annotations

import os
from typing import Any, Optional

import httpx
from mcp.server.fastmcp import Context, FastMCP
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


def build_mcp() -> FastMCP:
    """Build the FastMCP instance with all Catalyst tools registered."""
    mcp = FastMCP(
        "catalyst",
        instructions=(
            "Catalyst AI Datalake. Authenticate every call by sending your "
            "X-API-Key (or Authorization bearer) header on the MCP HTTP "
            "connection; your key's permissions bound what each tool can "
            "touch. Table identifiers are catalog.namespace.table."
        ),
        stateless_http=True,
        transport_security=_transport_security(),
    )

    # -- eventing ----------------------------------------------------------

    @mcp.tool()
    async def list_streams(ctx: Context) -> dict[str, Any]:
        """List Event Hub streams with retention policy and current length."""
        return await _proxy(ctx, "GET", "/event-hub/streams")

    @mcp.tool()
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

    @mcp.tool()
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

    @mcp.tool()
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

    @mcp.tool()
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

    @mcp.tool()
    async def list_namespaces(ctx: Context) -> dict[str, Any]:
        """List all namespaces in the lake (catalog.namespace, with tier)."""
        return await _proxy(ctx, "GET", "/namespaces")

    @mcp.tool()
    async def list_tables(ctx: Context) -> dict[str, Any]:
        """List all tables across all namespaces."""
        return await _proxy(ctx, "GET", "/tables")

    @mcp.tool()
    async def describe_table(
        ctx: Context, namespace: str, table_name: str
    ) -> dict[str, Any]:
        """Get a table's schema. namespace is catalog.namespace (e.g. baseball.mlb)."""
        return await _proxy(
            ctx, "GET", f"/tables/{namespace}/{table_name}/schema"
        )

    # -- query ----------------------------------------------------------------

    @mcp.tool()
    async def query_sql(ctx: Context, sql: str) -> dict[str, Any]:
        """Execute SQL against the lake (DuckDB dialect).

        Reference tables as catalog.namespace.table. Results are
        columnar: {"schema": [...], "data": {col: [values]}, "row_count": n}.
        """
        return await _proxy(ctx, "POST", "/query/sql", json_body={"sql": sql})

    @mcp.tool()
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
        return await _proxy(ctx, "POST", "/query/sql", json_body={"sql": sql})

    # -- agent topics -----------------------------------------------------------

    @mcp.tool()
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
