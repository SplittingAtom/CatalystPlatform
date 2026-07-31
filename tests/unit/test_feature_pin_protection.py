"""CAT-141 — maintenance pin-respect (spec D1: age-out, default 90 days).

Covers collect_protected_pins (window, fail-closed, unparseable pins) and
the _expire_snapshots clamp: a young dataset's pinned snapshot survives an
expiry run whose cutoff would have destroyed it; unpinned older snapshots
still expire; registry outage refuses expiry.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from core.feature_pin_protection import (
    PinProtectionUnavailable,
    collect_protected_pins,
    pin_protection_window_days,
)
from core.table_maintenance import TableMaintenanceService
from models.table_maintenance import (
    MaintenanceStatus,
    SnapshotExpirationOptions,
)

NOW = datetime.now(timezone.utc)


class TestCollectProtectedPins:
    def test_maps_snapshot_ids_to_dataset_names(self):
        repo = MagicMock()
        repo.pins_for_table.return_value = [
            {"id": "a", "name": "ds_one", "pinned_snapshot": "111"},
            {"id": "b", "name": "ds_two", "pinned_snapshot": "111"},
            {"id": "c", "name": "ds_three", "pinned_snapshot": "222"},
        ]
        protected = collect_protected_pins("cat.ns.t", window_days=90, repo=repo)
        assert protected == {111: ["ds_one", "ds_two"], 222: ["ds_three"]}
        repo.pins_for_table.assert_called_once_with("cat.ns.t", 90)

    def test_null_and_garbage_pins_skipped(self):
        repo = MagicMock()
        repo.pins_for_table.return_value = [
            {"id": "a", "name": "empty", "pinned_snapshot": None},
            {"id": "b", "name": "weird", "pinned_snapshot": "not-a-number"},
            {"id": "c", "name": "good", "pinned_snapshot": "5"},
        ]
        assert collect_protected_pins("t", window_days=90, repo=repo) == {5: ["good"]}

    def test_repo_failure_raises_unavailable(self):
        repo = MagicMock()
        repo.pins_for_table.side_effect = RuntimeError("db down")
        with pytest.raises(PinProtectionUnavailable):
            collect_protected_pins("t", window_days=90, repo=repo)

    def test_window_default_and_env_override(self, monkeypatch):
        monkeypatch.delenv("FEATURE_PIN_PROTECTION_DAYS", raising=False)
        assert pin_protection_window_days() == 90
        monkeypatch.setenv("FEATURE_PIN_PROTECTION_DAYS", "30")
        assert pin_protection_window_days() == 30
        monkeypatch.setenv("FEATURE_PIN_PROTECTION_DAYS", "junk")
        assert pin_protection_window_days() == 90


def _snapshot(snapshot_id: int, age_days: float):
    snap = MagicMock()
    snap.snapshot_id = snapshot_id
    snap.timestamp_ms = int((NOW - timedelta(days=age_days)).timestamp() * 1000)
    return snap


@pytest.fixture
def service():
    analyzer = MagicMock()
    analyzer.analyze.return_value.metrics = None
    svc = TableMaintenanceService(repository=MagicMock(), analyzer=analyzer)
    svc._catalog = MagicMock()
    return svc


def _run_expiry(svc, snapshots, protected, dry_run=True, max_age_days=7):
    table = MagicMock()
    table.snapshots.return_value = snapshots
    svc._catalog.get_table.return_value = table
    # _expire_snapshots imports collect_protected_pins at call time, so
    # patching the source module is sufficient.
    kwargs = (
        {"return_value": protected}
        if isinstance(protected, dict)
        else {"side_effect": protected}
    )
    with patch("core.feature_pin_protection.collect_protected_pins", **kwargs):
        return svc._expire_snapshots(
            table_identifier="cat.ns.t",
            namespace="cat.ns",
            table_name="t",
            options=SnapshotExpirationOptions(max_age_days=max_age_days, min_to_keep=1),
            dry_run=dry_run,
            trigger=MagicMock(),
            user_id=None,
        )


class TestExpiryClamp:
    def test_protected_pin_survives(self, service):
        """ac-1: cutoff clamps to the oldest protected snapshot — the pinned
        snapshot is no longer eligible for expiration."""
        snapshots = [
            _snapshot(1, age_days=100),  # old, unpinned → still expirable
            _snapshot(2, age_days=50),   # old, PINNED by young dataset
            _snapshot(3, age_days=1),    # current
        ]
        result = _run_expiry(service, snapshots, protected={2: ["young_ds"]})
        assert result.status == MaintenanceStatus.COMPLETED  # dry-run report
        preview = result.preview
        assert preview["pin_protection"]["clamped"] is True
        assert preview["pin_protection"]["protected_snapshot_ids"] == [2]
        assert preview["pin_protection"]["protected_by_datasets"] == ["young_ds"]
        # only snapshot 1 (older than the protected one) remains eligible
        assert preview["eligible_for_expiration"] == 1
        assert preview["oldest_snapshot_ids"] == [1]

    def test_no_pins_no_clamp(self, service):
        snapshots = [_snapshot(1, age_days=100), _snapshot(2, age_days=1)]
        result = _run_expiry(service, snapshots, protected={})
        assert result.preview["pin_protection"]["clamped"] is False
        assert result.preview["eligible_for_expiration"] == 1

    def test_pin_outside_window_not_protected(self, service):
        """ac-2: collect_protected_pins already filters by window (repo
        query); an unprotected old pin expires normally."""
        snapshots = [_snapshot(1, age_days=100), _snapshot(2, age_days=1)]
        # registry returned nothing because the dataset is older than 90d
        result = _run_expiry(service, snapshots, protected={})
        assert result.preview["eligible_for_expiration"] == 1

    def test_registry_unavailable_refuses_expiry(self, service):
        snapshots = [_snapshot(1, age_days=100)]
        result = _run_expiry(
            service, snapshots,
            protected=PinProtectionUnavailable("registry down"),
        )
        assert result.status == MaintenanceStatus.FAILED
        assert "pin protection" in result.message
