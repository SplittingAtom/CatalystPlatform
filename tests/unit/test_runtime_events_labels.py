"""Foundry Runtimes T3: canonical event dual-emit + k8s identity labels."""

from unittest.mock import patch

from core.compute import names
from core.event_publishers import publish_runtime_event


def test_publish_runtime_event_dual_emits_with_flag_and_type():
    published = []

    def _capture(stream, envelope):
        published.append((stream, envelope))

    with patch("core.event_publishers._safe_publish", _capture):
        publish_runtime_event(
            "hibernated", "ws-abc", "11111111-1111-1111-1111-111111111111",
            runtime_type="development", legacy_event="workspace.stopped",
            data={"reason": "idle"},
        )

    assert len(published) == 2
    canonical = published[0][1]
    legacy = published[1][1]
    # Canonical carries runtime_type and the new name; not deprecated.
    assert canonical.event_type == "compute.runtime.hibernated"
    assert canonical.data["runtime_type"] == "development"
    assert canonical.data["reason"] == "idle"
    assert canonical.metadata.deprecated is False
    assert canonical.subject.type == "runtime"
    # Legacy duplicate is the real old name, flagged deprecated.
    assert legacy.event_type == "workspace.stopped"
    assert legacy.metadata.deprecated is True
    assert legacy.data["runtime_type"] == "development"


def test_runtime_labels_carry_four_identifiers():
    labels = names.runtime_labels(
        "ws-abc", runtime_id="rid-1", runtime_type="development",
        workspace="acme", project="repo",
    )
    assert labels[names.RUNTIME_ID_LABEL] == "rid-1"
    assert labels[names.RUNTIME_TYPE_LABEL] == "development"
    assert labels[names.WORKSPACE_LABEL] == "acme"
    assert labels[names.PROJECT_LABEL] == "repo"
    # Legacy identity label preserved for reconciler mixed-label tolerance.
    assert labels["catalyst.io/workspace-slug"] == "ws-abc"
    assert labels["app.kubernetes.io/managed-by"] == "catalyst-compute"


def test_label_value_sanitizes_unsafe_chars():
    # A project ref with a slash is coerced to a valid label value.
    labels = names.runtime_labels(
        "ws-x", runtime_id="r", workspace="Acme Corp!", project="a/b",
    )
    assert labels[names.WORKSPACE_LABEL] == "Acme-Corp"
    assert labels[names.PROJECT_LABEL] == "a-b"


def test_selector_labels_are_minimal_and_stable():
    sel = names.workspace_selector_labels("ws-abc")
    assert sel == {"app": "catalyst-workspace", "catalyst.io/workspace-slug": "ws-abc"}
