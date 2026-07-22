"""Foundry Runtimes T6: named-query proxy vocabulary + window validation.

Covers spec acceptance: no free-form PromQL, unknown names -> 400, reserved
app_*/agent_* names -> 400.
"""

import pytest
from fastapi import HTTPException

from services.compute.metrics_proxy import (
    APP_QUERIES, RUNTIME_QUERIES, SCOPE_QUERIES,
    _validate_query_name, _validate_window,
)


def test_known_runtime_query_passes():
    _validate_query_name("runtime_cpu", set(RUNTIME_QUERIES))  # no raise


def test_unknown_query_is_400():
    with pytest.raises(HTTPException) as e:
        _validate_query_name("definitely_not_a_query", set(RUNTIME_QUERIES))
    assert e.value.status_code == 400
    assert "unknown" in e.value.detail.lower()


def test_app_query_is_live_v13():
    # v1.3: app_* queries are now valid for application Runtimes (no longer reserved).
    _validate_query_name("app_request_rate", set(RUNTIME_QUERIES) | set(APP_QUERIES))
    assert set(APP_QUERIES) == {"app_request_rate", "app_latency", "app_error_rate"}


def test_agent_query_is_live_v14():
    from services.compute.metrics_proxy import AGENT_QUERIES
    # v1.4: agent_* queries are now valid; nothing is reserved.
    _validate_query_name("agent_invocations", set(AGENT_QUERIES))
    assert set(AGENT_QUERIES) == {"agent_invocations", "agent_run_duration", "agent_queue_depth"}


def test_raw_promql_rejected_as_unknown():
    # A caller trying to smuggle PromQL as the query name is just "unknown".
    with pytest.raises(HTTPException) as e:
        _validate_query_name('rate(container_cpu_usage_seconds_total[5m])', set(RUNTIME_QUERIES))
    assert e.value.status_code == 400


def test_window_validation():
    assert _validate_window("1h") == (3600, 30)
    assert _validate_window("24h")[0] == 86400
    assert _validate_window("7d")[0] == 604800
    with pytest.raises(HTTPException) as e:
        _validate_window("90d")
    assert e.value.status_code == 400


def test_scope_query_names_are_exactly_two():
    assert SCOPE_QUERIES == {"workspace_rollup", "cluster_capacity"}
