"""D12: the repository must carry the sealed service-account pointer on every workspace row it loads —
the resume path reads it to inject the SA key instead of minting the owner's personal key."""

from uuid import uuid4

from core.compute.repository import _WORKSPACE_COLUMNS, _row_to_workspace


def _row(**over):
    base = {"id": uuid4(), "slug": "ws-1", "name": "agent--demo--sa-foundry-agent-demo--abcd", "status": "ready",
            "type": "agent", "runtime_id": uuid4(), "owner_id": uuid4(), "cpus": 1, "memory_mb": 1024, "storage_gb": 5,
            "namespace": "catalyst-ws-1", "locked": False, "created_at": "2026-10-01T00:00:00Z", "updated_at": "2026-10-01T00:00:00Z"}
    return {**base, **over}


def test_workspace_select_list_carries_the_headless_service_account():
    assert "w.headless_service_account_id" in _WORKSPACE_COLUMNS


def test_row_mapping_keeps_the_headless_service_account():
    sa = uuid4()
    assert _row_to_workspace(_row(headless_service_account_id=sa)).headless_service_account_id == sa
    assert _row_to_workspace(_row()).headless_service_account_id is None
