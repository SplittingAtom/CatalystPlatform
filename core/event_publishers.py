"""Module-specific event publishing helpers.

Each function constructs an EventEnvelope and publishes it via
publish_and_fanout(). All follow a fail-safe pattern: exceptions are
caught, logged, and silently swallowed so the caller is never impacted.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


def _safe_publish(stream: str, event: Any) -> Optional[str]:
    """Publish an event, swallowing all errors. Returns the entry id, or None."""
    try:
        from core.event_publisher import publish_and_fanout
        return publish_and_fanout(stream, event)
    except Exception as e:
        logger.warning("Event publish error on %s: %s", stream, e)
        return None


def _build_envelope(
    event_type: str,
    source: str,
    subject_type: str,
    subject_identifier: str,
    user_id: str = "system",
    user_email: str = "system",
    module: str = "catalog",
    subject_catalog: str = "",
    subject_namespace: str = "",
    data: Optional[dict[str, Any]] = None,
    deprecated: bool = False,
    scope: Optional[dict[str, str]] = None,
) -> Any:
    """Build an EventEnvelope. ``scope`` is the Workspace scope of the event
    (``core.event_scope.event_scope``); without one an event on a
    Workspace-scoped stream reaches super-admins only."""
    from models.events import Actor, ActorType, EventEnvelope, EventMetadata, Subject

    actor_type = ActorType.SYSTEM if user_id == "system" else ActorType.USER
    return EventEnvelope(
        event_type=event_type,
        source=source,
        actor=Actor(type=actor_type, id=str(user_id), name=user_email),
        subject=Subject(
            type=subject_type,
            identifier=subject_identifier,
            catalog=subject_catalog,
            namespace=subject_namespace,
        ),
        data=data or {},
        metadata=EventMetadata(module=module, deprecated=deprecated, **(scope or {})),
    )


def _runtime_scope(runtime: Any) -> dict[str, str]:
    """Workspace scope of a Runtime row; {} (super-admins only) on any error."""
    try:
        from core.event_scope import runtime_scope
        return runtime_scope(runtime)
    except Exception as e:
        logger.warning("Runtime event scope not resolved: %s", type(e).__name__)
        return {}


def publish_query_event(
    event_type: str,
    sql: str,
    user_id: str = "system",
    user_email: str = "system",
    duration_ms: Optional[float] = None,
    row_count: Optional[int] = None,
    error: Optional[str] = None,
) -> None:
    """Publish to events:query stream."""
    data: dict[str, Any] = {"sql_preview": sql[:200]}
    if duration_ms is not None:
        data["duration_ms"] = round(duration_ms, 2)
    if row_count is not None:
        data["row_count"] = row_count
    if error:
        data["error"] = error[:500]

    event = _build_envelope(
        event_type=event_type,
        source="query-service",
        subject_type="query",
        subject_identifier=sql[:100],
        user_id=user_id,
        user_email=user_email,
        module="query",
        data=data,
    )
    _safe_publish("events:query", event)


def publish_ingestion_event(
    event_type: str,
    table_identifier: str,
    user_id: str = "system",
    user_email: str = "system",
    source_type: str = "",
    rows: Optional[int] = None,
    error: Optional[str] = None,
    mode: Optional[str] = None,
    duration_ms: Optional[float] = None,
    job_id: Optional[str] = None,
    files: Optional[int] = None,
    rejected_rows: Optional[int] = None,
    rows_updated: Optional[int] = None,
    rows_inserted: Optional[int] = None,
    rejects_persist_failed: Optional[bool] = None,
) -> None:
    """Publish to events:ingestion stream."""
    parts = table_identifier.split(".")
    catalog = parts[0] if len(parts) >= 1 else ""
    namespace = parts[1] if len(parts) >= 2 else ""

    data: dict[str, Any] = {"table_identifier": table_identifier}
    if source_type:
        data["source_type"] = source_type
    if rows is not None:
        data["rows"] = rows
    if error:
        data["error"] = error[:500]
    if mode is not None:
        data["mode"] = mode
    if duration_ms is not None:
        data["duration_ms"] = round(duration_ms, 2)
    if job_id is not None:
        data["job_id"] = job_id
    if files is not None:
        data["files"] = files
    if rejected_rows is not None:
        data["rejected_rows"] = rejected_rows
    if rows_updated is not None:
        data["rows_updated"] = rows_updated
    if rows_inserted is not None:
        data["rows_inserted"] = rows_inserted
    if rejects_persist_failed is not None:
        data["rejects_persist_failed"] = rejects_persist_failed

    event = _build_envelope(
        event_type=event_type,
        source="ingestion-service",
        subject_type="table",
        subject_identifier=table_identifier,
        user_id=user_id,
        user_email=user_email,
        module="ingestion",
        subject_catalog=catalog,
        subject_namespace=namespace,
        data=data,
    )
    _safe_publish("events:ingestion", event)


def publish_schema_evolved(
    table_identifier: str,
    added_columns: list[str],
    user_id: str = "system",
    user_email: str = "system",
) -> None:
    """Publish schema.evolved to events:schema (opt-in ingest evolution)."""
    from core import event_types

    parts = table_identifier.split(".")
    catalog = parts[0] if len(parts) >= 1 else ""
    namespace = parts[1] if len(parts) >= 2 else ""

    event = _build_envelope(
        event_type=event_types.SCHEMA_EVOLVED,
        source="ingestion-service",
        subject_type="table",
        subject_identifier=table_identifier,
        user_id=user_id,
        user_email=user_email,
        module="ingestion",
        subject_catalog=catalog,
        subject_namespace=namespace,
        data={"table_identifier": table_identifier, "added_columns": added_columns},
    )
    _safe_publish("events:schema", event)


def publish_config_event(
    event_type: str,
    config_key: str,
    user_id: str = "system",
    user_email: str = "system",
    old_value: Optional[str] = None,
    new_value: Optional[str] = None,
) -> None:
    """Publish to events:config stream."""
    data: dict[str, Any] = {"config_key": config_key}
    if old_value is not None:
        data["old_value"] = str(old_value)[:200]
    if new_value is not None:
        data["new_value"] = str(new_value)[:200]

    event = _build_envelope(
        event_type=event_type,
        source="config-service",
        subject_type="config",
        subject_identifier=config_key,
        user_id=user_id,
        user_email=user_email,
        module="configurations",
        data=data,
    )
    _safe_publish("events:config", event)


def publish_scheduler_event(
    event_type: str,
    job_id: str,
    job_name: str,
    execution_id: Optional[str] = None,
    duration_ms: Optional[float] = None,
    error: Optional[str] = None,
) -> None:
    """Publish to events:scheduler stream."""
    data: dict[str, Any] = {"job_id": str(job_id), "job_name": job_name}
    if execution_id is not None:
        data["execution_id"] = str(execution_id)
    if duration_ms is not None:
        data["duration_ms"] = round(duration_ms, 2)
    if error:
        data["error"] = error[:500]

    event = _build_envelope(
        event_type=event_type,
        source="scheduler-service",
        subject_type="job",
        subject_identifier=job_name,
        module="scheduler",
        data=data,
    )
    _safe_publish("events:scheduler", event)


def publish_workload_event(
    event_type: str,
    workload_id: str,
    job_type: str = "",
    reactor_id: Optional[str] = None,
    reactor_name: Optional[str] = None,
    duration_ms: Optional[float] = None,
    rows_processed: Optional[int] = None,
    error: Optional[str] = None,
) -> None:
    """Publish to events:workloads stream."""
    data: dict[str, Any] = {"workload_id": str(workload_id)}
    if job_type:
        data["job_type"] = job_type
    if reactor_id:
        data["reactor_id"] = str(reactor_id)
    if reactor_name:
        data["reactor_name"] = reactor_name
    if duration_ms is not None:
        data["duration_ms"] = round(duration_ms, 2)
    if rows_processed is not None:
        data["rows_processed"] = rows_processed
    if error:
        data["error"] = error[:500]

    event = _build_envelope(
        event_type=event_type,
        source="dispatcher-service",
        subject_type="workload",
        subject_identifier=str(workload_id),
        module="scheduler",
        data=data,
    )
    _safe_publish("events:workloads", event)


def publish_system_event(
    event_type: str,
    component: str = "api",
    data: Optional[dict[str, Any]] = None,
) -> None:
    """Publish to events:system stream (actor is always SYSTEM)."""
    event = _build_envelope(
        event_type=event_type,
        source="catalyst-api",
        subject_type="system",
        subject_identifier=component,
        module="configurations",
        data=data or {},
    )
    _safe_publish("events:system", event)


def publish_auth_event(
    event_type: str,
    user_id: str = "system",
    user_email: str = "system",
    ip_address: Optional[str] = None,
    target_user_id: Optional[str] = None,
    target_email: Optional[str] = None,
    subject_type: str = "user",
    subject_identifier: Optional[str] = None,
    data: Optional[dict[str, Any]] = None,
) -> bool:
    """Publish to events:auth stream. Returns True when the event was published.

    Identity events go through ``core.auth_events`` (CAT-198), which passes
    ``subject_type``/``subject_identifier``/``data`` explicitly. The legacy
    keyword arguments keep their old meaning when ``data`` is not given.
    """
    if data is None:
        data = {}
        if ip_address:
            data["ip_address"] = ip_address
        if target_user_id:
            data["target_user_id"] = target_user_id
        if target_email:
            data["target_email"] = target_email

    event = _build_envelope(
        event_type=event_type,
        source="auth-service",
        subject_type=subject_type,
        subject_identifier=subject_identifier if subject_identifier is not None else user_email,
        user_id=user_id,
        user_email=user_email,
        module="user_management",
        data=data,
    )
    return _safe_publish("events:auth", event) is not None


def publish_compute_event(
    event_type: str,
    workspace_slug: str,
    workspace_id: str,
    user_id: str = "system",
    user_email: str = "system",
    data: Optional[dict[str, Any]] = None,
) -> None:
    """Publish a compute lifecycle event to ``events:compute``.

    Fail-safe like every other publisher here — compute operations must
    never fail because the event hub is down.
    """
    envelope = _build_envelope(
        event_type=event_type,
        source="compute",
        subject_type="workspace",
        subject_identifier=workspace_slug,
        user_id=user_id,
        user_email=user_email,
        module="compute",
        data={"workspace_id": str(workspace_id), **(data or {})},
    )
    _safe_publish("events:compute", envelope)


AGENT_RUNTIME_VERBS = ("woke", "hibernated", "materialized")
AGENT_TOOL_VERBS = ("approved", "denied", "expired")
AGENT_MCP_VERBS = ("connected", "tools_changed", "revoked")


def publish_agent_mcp_event(
    verb: str,
    workspace_ref: str,
    *,
    user_id: str = "system",
    user_email: str = "system",
    data: Optional[dict[str, Any]] = None,
) -> None:
    """Publish ``agent.mcp.<verb>`` on ``events:compute`` (fc2ee8af D7): registration /
    connection ids, server name, tool NAMES that changed — never a credential or a token."""
    if verb not in AGENT_MCP_VERBS:
        raise ValueError(f"unknown agent mcp verb: {verb!r}")
    payload = {"workspace_ref": workspace_ref, "runtime_type": "agent", **(data or {})}
    _safe_publish("events:compute", _build_envelope(
        event_type=f"agent.mcp.{verb}", source="compute", subject_type="workspace",
        subject_identifier=workspace_ref, user_id=user_id, user_email=user_email, module="compute", data=payload,
    ))


def publish_agent_tool_event(
    verb: str,
    workspace_slug: str,
    workspace_id: Any,
    *,
    user_id: str = "system",
    user_email: str = "system",
    data: Optional[dict[str, Any]] = None,
) -> None:
    """Publish ``agent.tool.<verb>`` on ``events:compute`` (fc2ee8af D9) — metadata
    only: session, approval id, tool name, decider. Never the arguments."""
    if verb not in AGENT_TOOL_VERBS:
        raise ValueError(f"unknown agent tool verb: {verb!r}")
    payload = {"workspace_id": str(workspace_id), "runtime_type": "agent", **(data or {})}
    _safe_publish("events:compute", _build_envelope(
        event_type=f"agent.tool.{verb}", source="compute", subject_type="runtime",
        subject_identifier=workspace_slug, user_id=user_id, user_email=user_email, module="compute", data=payload,
    ))


def publish_agent_runtime_event(
    verb: str,
    workspace_slug: str,
    workspace_id: Any,
    *,
    user_id: str = "system",
    user_email: str = "system",
    data: Optional[dict[str, Any]] = None,
) -> None:
    """Publish ``agent.runtime.<verb>`` on ``events:compute`` (Catalyst Agents
    spec fc2ee8af). ``verb`` is ``woke``, ``hibernated`` or ``materialized``
    (45224610: names/counts of what a wake materialized, never values); metadata only.
    Fail-safe on the transport, loud on a bad verb."""
    if verb not in AGENT_RUNTIME_VERBS:
        raise ValueError(f"unknown agent runtime verb: {verb!r}")
    payload = {"workspace_id": str(workspace_id), "runtime_type": "agent", **(data or {})}
    _safe_publish("events:compute", _build_envelope(
        event_type=f"agent.runtime.{verb}",
        source="compute",
        subject_type="runtime",
        subject_identifier=workspace_slug,
        user_id=user_id, user_email=user_email, module="compute",
        data=payload,
    ))


def publish_runtime_event(
    verb: str,
    workspace_slug: str,
    workspace_id: str,
    *,
    runtime_type: str = "development",
    legacy_event: Optional[str] = None,
    user_id: str = "system",
    user_email: str = "system",
    data: Optional[dict[str, Any]] = None,
    runtime: Any = None,
) -> None:
    """Publish a canonical Foundry Runtime lifecycle event (spec D21).

    ``runtime`` is the Runtime row. Its Workspace, owner and access tier go
    into the envelope so that subscribers receive only their own Workspaces'
    events (CAT-396); without it the event reaches super-admins only.

    Emits ``compute.runtime.<verb>`` on ``events:compute`` with ``runtime_type``
    in the payload, then — for one release — dual-emits the legacy
    ``workspace.*`` name (``legacy_event``) flagged ``deprecated: true`` in the
    envelope metadata so internal consumers can migrate to the new names.

    ``verb`` is one of created|started|hibernated|woken|deleted. Fail-safe.
    """
    rt = str(getattr(runtime_type, "value", runtime_type) or "development")
    payload = {"workspace_id": str(workspace_id), "runtime_type": rt, **(data or {})}
    scope = _runtime_scope(runtime)

    _safe_publish("events:compute", _build_envelope(
        event_type=f"compute.runtime.{verb}",
        source="compute",
        subject_type="runtime",
        subject_identifier=workspace_slug,
        user_id=user_id, user_email=user_email, module="compute",
        data=payload, scope=scope,
    ))

    if legacy_event:
        _safe_publish("events:compute", _build_envelope(
            event_type=legacy_event,
            source="compute",
            subject_type="workspace",
            subject_identifier=workspace_slug,
            user_id=user_id, user_email=user_email, module="compute",
            data=payload,
            deprecated=True, scope=scope,
        ))


APPLICATION_EVENT_VERBS = ("deployed", "failed", "unhealthy")
_APPLICATION_REASON_CHARS = 500


def publish_application_event(
    verb: str,
    runtime: Any,
    *,
    user_id: str = "system",
    user_email: str = "system",
    data: Optional[dict[str, Any]] = None,
) -> None:
    """Publish ``compute.application.<verb>`` on ``events:compute`` (CAT-396).

    ``deployed``: a deploy or rollback finished, or a new application became
    ready. ``failed``: a deploy, a rollback or the first start did not finish.
    ``unhealthy``: an application that was serving stopped doing so.

    The payload names the application and, where it applies, the deploy
    attempt, the git ref and commit, the step and a reason. It never carries
    log output, environment values or credentials. Fail-safe on the
    transport, loud on a bad verb.
    """
    if verb not in APPLICATION_EVENT_VERBS:
        raise ValueError(f"unknown application event verb: {verb!r}")
    payload: dict[str, Any] = {
        "runtime_id": str(getattr(runtime, "id", "")),
        "workspace_id": str(getattr(runtime, "id", "")),
        "runtime_type": "application",
        "name": getattr(runtime, "name", None),
        "project_ref": getattr(runtime, "project_ref", None),
        "workspace_ref": getattr(runtime, "workspace_ref", None),
        **(data or {}),
    }
    if isinstance(payload.get("reason"), str):
        payload["reason"] = payload["reason"][:_APPLICATION_REASON_CHARS]
    _safe_publish("events:compute", _build_envelope(
        event_type=f"compute.application.{verb}",
        source="compute",
        subject_type="application",
        subject_identifier=str(getattr(runtime, "slug", "")),
        user_id=user_id, user_email=user_email, module="compute",
        data=payload, scope=_runtime_scope(runtime),
    ))


def publish_reaction_event(
    verb: str,
    reaction_id: str,
    reaction_name: str,
    *,
    correlation_id: Optional[str] = None,
    user_id: str = "system",
    data: Optional[dict[str, Any]] = None,
) -> None:
    """Publish a Reaction lifecycle/decision event (spec 0caa3c5e P2):
    ``reaction.<verb>`` on ``events:system`` — verbs armed|disarmed|tripped|
    matched|spawned|skipped. Carries the source ``correlation_id`` so a
    dispatch decision threads with the event that caused it. Fail-safe."""
    from models.events import (
        Actor, ActorType, EventEnvelope, EventMetadata, Subject,
    )
    payload = {"reaction_id": str(reaction_id), "reaction_name": reaction_name, **(data or {})}
    env = EventEnvelope(
        event_type=f"reaction.{verb}",
        source="reaction-dispatcher",
        actor=Actor(
            type=ActorType.SYSTEM if user_id == "system" else ActorType.USER,
            id=str(user_id), name="reaction-dispatcher"),
        subject=Subject(type="reaction", identifier=str(reaction_id)),
        data=payload,
        metadata=EventMetadata(module="reactions"),
    )
    if correlation_id:
        env.correlation_id = correlation_id
    _safe_publish("events:system", env)


def publish_agent_result(
    workspace_slug: str,
    workspace_id: str,
    *,
    correlation_id: str,
    reaction_id: Optional[str],
    state: str,
    exit_code: Optional[int],
    output: str,
) -> None:
    """Close the loop (spec 0caa3c5e P2 result-loop): a finished Agent Runtime
    publishes its result to ``agents:results`` as an AGENT actor, carrying the
    **source correlation_id** so the result can match the next Reaction and
    cascades emerge for free — all reconstructable from catalyst.system.events."""
    from models.events import (
        Actor, ActorType, EventEnvelope, EventMetadata, Subject,
    )
    env = EventEnvelope(
        event_type="agent.result",
        source="agent-runtime",
        actor=Actor(type=ActorType.AGENT, id=str(workspace_id), name=workspace_slug),
        subject=Subject(type="agent_result", identifier=workspace_slug),
        data={
            "workspace_id": str(workspace_id),
            "reaction_id": str(reaction_id) if reaction_id else None,
            "state": state,
            "exit_code": exit_code,
            "output": (output or "")[:8000],
        },
        metadata=EventMetadata(module="agents"),
    )
    env.correlation_id = correlation_id
    _safe_publish("agents:results", env)


def publish_envvar_event(
    event_type: str,
    *,
    scope_level: str,
    scope_ref: Optional[str],
    key: str,
    var_type: str,
    user_id: str = "system",
    user_email: str = "system",
) -> None:
    """Publish an env-var MUTATION event (``compute.envvar.created`` /
    ``.updated`` / ``.deleted``) to ``events:compute``.

    METADATA ONLY — the value is NEVER included (uniform rule so a mislabeled
    secret can't leak into the event stream). Fail-safe like all publishers.
    """
    envelope = _build_envelope(
        event_type=event_type,
        source="compute",
        subject_type="envvar",
        subject_identifier=f"{scope_level}:{scope_ref or ''}:{key}",
        user_id=user_id,
        user_email=user_email,
        module="compute",
        data={
            "scope_level": scope_level,
            "scope_ref": scope_ref,
            "key": key,
            "type": var_type,
        },
    )
    _safe_publish("events:compute", envelope)


def publish_feature_event(
    event_type: str,
    subject_type: str,
    subject_identifier: str,
    user_id: str = "system",
    user_email: str = "system",
    subject_catalog: str = "",
    subject_namespace: str = "",
    data: Optional[dict[str, Any]] = None,
) -> None:
    """Publish a Feature Store registry event to events:features.

    Emits ``feature.entity.created`` / ``feature.view.created|updated|deleted``
    (core.event_types) in the standard envelope, so registry mutations land in
    the durable ``catalyst.system.events`` log. Fail-safe like all publishers.
    """
    envelope = _build_envelope(
        event_type=event_type,
        source="feature-registry",
        subject_type=subject_type,
        subject_identifier=subject_identifier,
        user_id=user_id,
        user_email=user_email,
        module="features",
        subject_catalog=subject_catalog,
        subject_namespace=subject_namespace,
        data=data or {},
    )
    _safe_publish("events:features", envelope)
