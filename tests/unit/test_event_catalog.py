"""The event catalog is complete, true and holds nothing real (CAT-398)."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest

from core import event_publishers as pub
from core import event_types as et
from core.event_catalog import EVENT_CATALOG, sample_envelope
from core.event_hub import FIREHOSE_STREAM, STREAM_RETENTION
from core.event_scope import ReaderScope, entry_visible
from models.events import EventEnvelope
from tests.unit.published_event_types import (
    ROOT, Scanner, Unresolved, load, platform_files, published_event_types,
)

PUBLISHED = {(stream, t) for stream, types in published_event_types().items() for t in types}
CATALOGUED = {(e.stream, t) for t, e in EVENT_CATALOG.items()}
ENTRIES = pytest.mark.parametrize("entry", EVENT_CATALOG.values(), ids=lambda e: e.event_type)

_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool,
          "array": list, "object": dict, "null": type(None)}


def violations(schema: dict, value: dict) -> list[str]:
    """The part of JSON Schema the catalog uses: required, type, items."""
    out = [f"{k} is missing" for k in schema["required"] if k not in value]
    for key, v in value.items():
        spec = schema["properties"].get(key)
        if spec is None:
            out.append(f"{key} is not in the schema")
            continue
        kinds = spec["type"] if isinstance(spec["type"], list) else [spec["type"]]
        if not any(isinstance(v, _TYPES[k]) and not (isinstance(v, bool) and k in ("integer", "number"))
                   for k in kinds):
            out.append(f"{key} is {type(v).__name__}, not {kinds}")
        for item in v if isinstance(v, list) and "items" in spec else []:
            if not isinstance(item, _TYPES[spec["items"]["type"]]):
                out.append(f"{key} has a {type(item).__name__}")
    return out


# ===========================================================================
# ac-1: complete
# ===========================================================================


def test_every_published_type_is_in_the_catalog():
    missing = PUBLISHED - CATALOGUED
    assert not missing, (
        "published but not described; add an EventType in core/event_catalog/: "
        f"{sorted(missing)}")


def test_no_entry_is_left_over():
    left = {(e.stream, e.event_type) for e in EVENT_CATALOG.values()
            if e.published_by == "platform"} - PUBLISHED
    assert not left, f"nobody publishes these any more; delete their entries: {sorted(left)}"


def test_client_conventions_are_only_on_the_agent_streams():
    for entry in EVENT_CATALOG.values():
        if entry.published_by != "platform":
            assert entry.published_by == "clients" and entry.stream.startswith("agents:")


def test_the_scan_finds_what_is_known_to_be_published():
    """A scan that finds nothing would make the tests above pass for nothing."""
    for known in [("events:query", et.QUERY_EXECUTED), ("events:auth", et.USER_LOGIN),
                  ("events:catalog", et.TABLE_CREATED), ("events:compute", "compute.runtime.ready"),
                  ("events:compute", "compute.application.unhealthy"), ("events:compute", "workspace.stopped"),
                  ("events:serving", "serving.deployment.failed"), ("events:models", "models.quota.warning"),
                  ("events:system", "reaction.tripped"), ("events:ingestion", et.INGESTION_COMPLETED),
                  ("agents:results", "agent.result"), ("agents:messages", et.AGENT_MESSAGE_POSTED)]:
        assert known in PUBLISHED


def _scan_with(source: str) -> dict:
    return Scanner(load({**platform_files(), "core/new_publisher.py": source})).published()


def test_a_new_event_type_is_found():
    found = _scan_with("""
from core.event_publishers import publish_config_event, publish_runtime_event
def a(rt):
    publish_config_event("config.brand_new", "k")
    publish_runtime_event("teleported", "slug", "id", runtime=rt)
""")
    assert "config.brand_new" in found["events:config"]
    assert "compute.runtime.teleported" in found["events:compute"]


def test_a_type_that_cannot_be_read_fails_instead_of_being_skipped():
    with pytest.raises(Unresolved):
        _scan_with("""
from core.event_publishers import publish_config_event
def a():
    publish_config_event(input(), "k")
""")


def test_events_reach_a_stream_only_through_the_scanned_code():
    """The scan looks at EventEnvelope. Somebody who writes to a stream without
    one would be missed, so nobody may."""
    allowed = {"core/event_hub.py",
               "services/workspaces/app/events.py"}  # events:forge, not an Event Hub stream
    direct = {path for path, source in platform_files().items() if ".xadd(" in source}
    assert direct <= allowed
    for folder in ("scripts", "docker", "terminal"):
        for path in (ROOT / folder).rglob("*.py"):
            assert "EventEnvelope(" not in path.read_text(errors="replace"), path


# ===========================================================================
# True
# ===========================================================================


@ENTRIES
def test_entry_is_usable(entry):
    assert entry.stream in set(STREAM_RETENTION) - {FIREHOSE_STREAM}
    assert entry.description.endswith(".") and len(entry.description) > 10
    names = [f.name for f in entry.fields]
    assert len(names) == len(set(names)) and all(f.description for f in entry.fields)
    assert entry.deprecated == (entry.replaced_by is not None)
    if entry.replaced_by:
        assert EVENT_CATALOG[entry.replaced_by].stream == entry.stream

    detail = json.loads(json.dumps(entry.detail()))
    assert violations(detail["data_schema"], detail["sample"]["data"]) == []
    envelope = EventEnvelope(**detail["sample"])
    # A sample survives the stream like a real event does.
    assert EventEnvelope.from_stream_dict(envelope.to_stream_dict()).data == envelope.data
    assert envelope.metadata.test is False


@ENTRIES
def test_the_stated_audience_is_the_one_the_workspace_rule_gives(entry):
    fields = sample_envelope(entry).to_stream_dict()
    outsider = ReaderScope(user_id="x", workspaces=frozenset({"another-workspace"}))
    member = ReaderScope(user_id="x", workspaces=frozenset({"example-workspace"}))
    admin = ReaderScope(user_id="x", all_workspaces=True)
    seen = [entry_visible(entry.stream, fields, s) for s in (outsider, member, admin)]
    assert seen == {"stream_readers": [True, True, True], "workspace_members": [False, True, True],
                    "super_admins": [False, False, True]}[entry.audience]


_RUNTIME = SimpleNamespace(id=uuid4(), name="App", slug="app", project_ref="acme/p",
                           workspace_ref="acme", owner_id=uuid4(), type="application",
                           access_tier="workspace")
_PUBLISHERS = [
    lambda: pub.publish_query_event(et.QUERY_EXECUTED, "SELECT 1", duration_ms=1.234, row_count=1),
    lambda: pub.publish_query_event(et.QUERY_FAILED, "SELECT x", error="no"),
    lambda: pub.publish_ingestion_event(
        et.INGESTION_COMPLETED, "a.b.c", source_type="csv", rows=1, mode="append", duration_ms=3.0,
        job_id="j", files=1, rows_updated=1, rows_inserted=1),
    lambda: pub.publish_ingestion_event(et.INGESTION_FAILED, "a.b.c", error="no", source_type="csv"),
    lambda: pub.publish_ingestion_event(
        et.INGESTION_REJECTED, "a.b.c", source_type="csv", rejected_rows=1, rejects_persist_failed=False),
    lambda: pub.publish_schema_evolved("a.b.c", ["x"]),
    lambda: pub.publish_config_event(et.FLAG_TOGGLED, "k", new_value="True"),
    lambda: pub.publish_scheduler_event(et.JOB_COMPLETED, "j", "n", execution_id="e", duration_ms=1.0),
    lambda: pub.publish_workload_event(
        et.WORKLOAD_COMPLETED, "w", job_type="query", reactor_id="r", duration_ms=1.0, rows_processed=2),
    lambda: pub.publish_system_event(et.SYSTEM_STARTED),
    lambda: pub.publish_runtime_event("created", "s", uuid4(), legacy_event="workspace.created",
                                      runtime=_RUNTIME, data={"runtime_id": "x"}),
    lambda: pub.publish_runtime_event("ready", "s", uuid4(), runtime=_RUNTIME),
    lambda: pub.publish_application_event("deployed", _RUNTIME, data={
        "kind": "deploy", "deploy_id": "d", "ref": "main", "commit_sha": "abc"}),
    lambda: pub.publish_application_event("failed", _RUNTIME, data={
        "kind": "provision", "step": "start", "reason": "no"}),
    lambda: pub.publish_envvar_event("compute.envvar.created", scope_level="platform", scope_ref=None,
                                     key="K", var_type="secret"),
    lambda: pub.publish_agent_result("s", "i", correlation_id="c", reaction_id=None, state="failed",
                                     exit_code=None, output="x"),
    lambda: pub.publish_reaction_event("armed", "r", "n"),
]


@pytest.mark.parametrize("publish", _PUBLISHERS)
def test_real_publishers_match_their_entry(publish):
    sent = []
    with patch.object(pub, "_safe_publish", lambda stream, event: sent.append((stream, event))):
        publish()
    assert sent
    for stream, event in sent:
        entry = EVENT_CATALOG[event.event_type]
        assert violations(entry.data_schema(), event.data) == []
        assert (entry.stream, entry.source, entry.module, entry.subject_type, entry.deprecated) == (
            stream, event.source, event.metadata.module, event.subject.type, event.metadata.deprecated)


# ===========================================================================
# Nothing real in the samples
# ===========================================================================


def test_samples_hold_no_real_data_hosts_or_keys():
    text = json.dumps([e.detail() for e in EVENT_CATALOG.values()])
    assert not re.search(r"splittingatom|\.svc|\.local\b|localhost|https?://(?!json-schema\.org/)",
                         text, re.I)
    assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", text)                 # IP addresses
    assert not re.search(r"\b(sk|pk|rk|ghp|gho|hdn)[_-][A-Za-z0-9_-]{8,}|eyJ[A-Za-z0-9_-]{10,}|AKIA", text)
    assert set(re.findall(r"[\w.+-]+@([\w.-]+)", text)) <= {"example.com"}
    ids = set(re.findall(r"[0-9a-f]{8}-[0-9a-f-]{27}", text))
    assert ids and all(i.startswith("00000000-0000-4000-8000-") for i in ids)
