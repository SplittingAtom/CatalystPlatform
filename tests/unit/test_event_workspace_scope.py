"""Workspace scoping of the Foundry event streams (CAT-396).

The rule (core/event_scope.py), the membership lookup and its failure mode,
the publishers' stamps, and a refusal test for every read path.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import event_scope
from core.event_scope import (
    ReaderScope, ScopeUnavailable, deployment_scope, entry_visible, event_scope as make_scope,
    resolve_reader_scope, runtime_scope,
)
from models.events import EventEnvelope, EventMetadata, Subject

REPO = Path(__file__).resolve().parents[2]
ALICE = str(uuid4())
BOB = str(uuid4())


def _fields(stream_scope: dict, event_type: str = "serving.deployment.deployed",
            origin: str | None = None) -> dict:
    env = EventEnvelope(
        event_type=event_type, source="serving",
        subject=Subject(type="model_deployment", identifier="d1"),
        data={"workspace": stream_scope.get("workspace", "")},
        metadata=EventMetadata(module="serving", **stream_scope),
    )
    fields = env.to_stream_dict()
    if origin is not None:
        fields["stream"] = origin
    return fields


ACME = make_scope("acme", ALICE, private=False)
ACME_PRIVATE = make_scope("acme", ALICE, private=True)
OTHER = make_scope("other", BOB, private=False)


@pytest.fixture(autouse=True)
def _fresh_cache():
    event_scope.reset_scope_cache()
    yield
    event_scope.reset_scope_cache()


# ===========================================================================
# The rule
# ===========================================================================


class TestEntryVisible:
    member = ReaderScope(user_id=BOB, workspaces=frozenset({"acme"}))
    owner = ReaderScope(user_id=ALICE, workspaces=frozenset({"acme"}))
    outsider = ReaderScope(user_id=BOB, workspaces=frozenset({"elsewhere"}))
    admin = ReaderScope(user_id="root", all_workspaces=True)

    def test_member_sees_their_workspace(self):
        assert entry_visible("events:serving", _fields(ACME), self.member)

    def test_never_another_workspace(self):
        assert not entry_visible("events:serving", _fields(OTHER), self.member)
        assert not entry_visible("events:compute", _fields(ACME), self.outsider)

    def test_private_is_for_its_owner_only(self):
        assert entry_visible("events:serving", _fields(ACME_PRIVATE), self.owner)
        assert not entry_visible("events:serving", _fields(ACME_PRIVATE), self.member)

    def test_private_owner_who_left_the_workspace_sees_nothing(self):
        left = ReaderScope(user_id=ALICE, workspaces=frozenset())
        assert not entry_visible("events:serving", _fields(ACME_PRIVATE), left)

    def test_super_admin_sees_everything(self):
        for scope in (ACME, ACME_PRIVATE, OTHER, {}):
            assert entry_visible("events:compute", _fields(scope), self.admin)

    @pytest.mark.parametrize("metadata", [
        {},                                                     # no scope at all
        {"workspace": "acme"},                                  # no visibility
        {"workspace": "acme", "visibility": "public"},          # unknown visibility
        {"workspace": "acme", "visibility": "private"},         # private, no owner
        {"workspace": "", "visibility": "workspace"},
        {"workspace": "../acme", "visibility": "workspace"},    # not a Workspace ref
    ])
    def test_undetermined_scope_reaches_nobody_but_super_admins(self, metadata):
        fields = _fields({})
        fields["metadata"] = json.dumps({"module": "serving", **metadata})
        assert not entry_visible("events:serving", fields, self.member)
        assert not entry_visible("events:serving", fields, self.owner)
        assert entry_visible("events:serving", fields, self.admin)

    @pytest.mark.parametrize("raw", ["not json", "[]", "null", ""])
    def test_unreadable_metadata_is_refused(self, raw):
        fields = _fields(ACME)
        fields["metadata"] = raw
        assert not entry_visible("events:serving", fields, self.member)

    def test_no_scope_is_refused(self):
        assert not entry_visible("events:serving", _fields(ACME), None)

    def test_other_streams_are_not_this_rules_business(self):
        assert entry_visible("events:catalog", _fields({}), None)
        assert entry_visible("events:catalog", _fields({}), self.outsider)

    def test_firehose_uses_the_origin_stream(self):
        mine = _fields(ACME, origin="events:serving")
        theirs = _fields(OTHER, origin="events:compute")
        catalog = _fields({}, origin="events:catalog")
        assert entry_visible("events:all", mine, self.member)
        assert not entry_visible("events:all", theirs, self.member)
        assert entry_visible("events:all", catalog, self.member)
        assert entry_visible("events:all", catalog, None)

    def test_firehose_entry_of_unknown_origin_is_refused(self):
        assert not entry_visible("events:all", _fields(ACME), self.member)
        assert entry_visible("events:all", _fields(ACME), self.admin)

    def test_workspace_ref_is_compared_case_insensitively(self):
        fields = _fields({})
        fields["metadata"] = json.dumps({"workspace": "ACME", "visibility": "workspace"})
        assert entry_visible("events:serving", fields, self.member)


# ===========================================================================
# Stamps
# ===========================================================================


class TestStamps:
    def test_runtime_scope_uses_workspace_ref_then_project_org(self):
        row = SimpleNamespace(workspace_ref="Acme", project_ref="x/y", owner_id=ALICE,
                              type=SimpleNamespace(value="application"),
                              access_tier=SimpleNamespace(value="workspace"))
        assert runtime_scope(row) == {"workspace": "acme", "visibility": "workspace",
                                      "owner_id": ALICE}
        row = SimpleNamespace(workspace_ref=None, project_ref="acme/app", owner_id=ALICE,
                              type="application", access_tier="private")
        assert runtime_scope(row) == {"workspace": "acme", "visibility": "private",
                                      "owner_id": ALICE}

    @pytest.mark.parametrize("rtype,tier", [
        ("model", "private"), ("model", "workspace"), ("model", "authenticated"),
        ("model", "public"), ("model", None), (None, "workspace"), ("new-type", "workspace"),
        ("application", None), ("application", "new-tier"), ("development", None)])
    def test_runtime_not_known_to_be_shared_stays_with_its_owner(self, rtype, tier):
        """A model container's tier is the column default, "workspace": it says
        nothing about who may know of the deployment."""
        row = SimpleNamespace(workspace_ref="acme", project_ref=None, owner_id=ALICE,
                              type=rtype, access_tier=tier)
        assert runtime_scope(row) == ACME_PRIVATE

    def test_no_runtime_event_shows_what_the_lists_hide(self):
        """core/event_scope.py and services/compute/runtime_rows.py state one
        rule twice; every type and tier there is must agree."""
        from models.compute import AccessTier, RuntimeType
        from services.compute.runtime_rows import hidden_from_members

        for rtype in RuntimeType:
            for tier in AccessTier:
                row = SimpleNamespace(workspace_ref="acme", project_ref=None, owner_id=ALICE,
                                      type=rtype, access_tier=tier)
                shown = runtime_scope(row)["visibility"] == "workspace"
                assert not (shown and hidden_from_members(row)), (rtype, tier)
                if rtype is not RuntimeType.MODEL:
                    assert shown == (tier is not AccessTier.PRIVATE), (rtype, tier)

    @pytest.mark.parametrize("verb", [
        "created", "ready", "updated", "hibernated", "woken", "paused", "unpaused",
        "unstable", "deleted"])
    def test_model_container_events_reach_only_the_owner(self, verb):
        from core import event_publishers

        row = SimpleNamespace(workspace_ref="acme", project_ref="acme/p", owner_id=ALICE,
                              type="model", access_tier="workspace")
        sent = []
        with patch.object(event_publishers, "_safe_publish",
                          side_effect=lambda s, e: sent.append(e.to_stream_dict())):
            event_publishers.publish_runtime_event(
                verb, "slug", "id-1", runtime=row, legacy_event=f"workspace.{verb}")
        acme = frozenset({"acme"})
        assert len(sent) == 2
        for fields in sent:
            assert not entry_visible("events:compute", fields, ReaderScope(BOB, acme))
            assert entry_visible("events:compute", fields, ReaderScope(ALICE, acme))
            assert entry_visible("events:compute", fields, ReaderScope(BOB, all_workspaces=True))

    def test_unattributed_runtime_has_no_scope(self):
        row = SimpleNamespace(workspace_ref=None, project_ref=None, owner_id=ALICE,
                              access_tier="workspace")
        assert runtime_scope(row) == {}
        assert runtime_scope(None) == {}

    def test_deployment_scope(self):
        assert deployment_scope("acme", {"access": "workspace", "owner_id": ALICE}) == ACME
        assert deployment_scope("acme", {"access": "private", "owner_id": ALICE}) == ACME_PRIVATE
        # Anything that is not explicitly "workspace" is private.
        assert deployment_scope("acme", {"owner_id": ALICE})["visibility"] == "private"
        assert deployment_scope("acme", None) == {}

    def test_publish_runtime_event_stamps_both_names(self):
        from core import event_publishers

        row = SimpleNamespace(workspace_ref="acme", project_ref=None, owner_id=ALICE,
                              access_tier="private")
        sent = []
        with patch.object(event_publishers, "_safe_publish",
                          side_effect=lambda s, e: sent.append((s, e))):
            event_publishers.publish_runtime_event(
                "created", "slug", "id-1", runtime=row, legacy_event="workspace.created")
            event_publishers.publish_runtime_event("ready", "slug", "id-1")
        assert [s for s, _ in sent] == ["events:compute"] * 3
        for _, env in sent[:2]:
            assert (env.metadata.workspace, env.metadata.visibility, env.metadata.owner_id) == (
                "acme", "private", ALICE)
        # No row given: no scope, so super-admins only.
        assert sent[2][1].metadata.workspace == ""
        assert not entry_visible("events:compute", sent[2][1].to_stream_dict(),
                                 ReaderScope(user_id=ALICE, workspaces=frozenset({"acme"})))

    def test_application_events(self):
        from core import event_publishers

        row = SimpleNamespace(id="rt-1", slug="shop", name="Shop", workspace_ref="acme",
                              project_ref="acme/shop", owner_id=ALICE, access_tier="workspace")
        sent = []
        with patch.object(event_publishers, "_safe_publish",
                          side_effect=lambda s, e: sent.append((s, e))):
            for verb in event_publishers.APPLICATION_EVENT_VERBS:
                event_publishers.publish_application_event(
                    verb, row, data={"reason": "x" * 2000})
        assert [e.event_type for _, e in sent] == [
            "compute.application.deployed", "compute.application.failed",
            "compute.application.unhealthy"]
        for stream, env in sent:
            assert stream == "events:compute"
            assert env.subject.type == "application" and env.subject.identifier == "shop"
            assert env.metadata.workspace == "acme"
            assert len(env.data["reason"]) == 500
        with pytest.raises(ValueError):
            event_publishers.publish_application_event("exploded", row)

    def _serving(self, event_type, data, **kwargs):
        from services.serving import events as serving_events

        hub = MagicMock()
        with patch("core.event_hub.get_event_hub", return_value=hub):
            serving_events.publish_serving_event(event_type, "subject", data, **kwargs)
        return hub.publish.call_args[0][1]

    def test_serving_model_events_are_workspace_visible(self):
        env = self._serving("serving.model.registered", {"workspace": "acme"})
        assert (env.metadata.workspace, env.metadata.visibility) == ("acme", "workspace")

    def test_serving_deployment_event_follows_the_deployment(self):
        env = self._serving("serving.deployment.deployed", {"workspace": "acme"},
                            deployment={"access": "private", "owner_id": ALICE})
        assert (env.metadata.visibility, env.metadata.owner_id) == ("private", ALICE)

    @pytest.mark.parametrize("event_type", [
        "serving.deployment.failed", "serving.deployment.unhealthy", "serving.key.created"])
    def test_serving_deployment_event_without_a_deployment_has_no_scope(self, event_type):
        env = self._serving(event_type, {"workspace": "acme"})
        assert env.metadata.workspace == ""

    def test_serving_error_text_is_capped(self):
        env = self._serving("serving.deployment.failed",
                            {"workspace": "acme", "error": "e" * 5000},
                            deployment={"access": "workspace", "owner_id": ALICE})
        assert len(env.data["error"]) == 500

    def test_every_deployment_and_key_event_states_its_scope(self):
        """A call site that forgets ``deployment=`` would publish an event
        nobody but super-admins can see. Catch it here, not in production."""
        missing = []
        for path in sorted((REPO / "services" / "serving").glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text())):
                if not (isinstance(node, ast.Call)
                        and getattr(node.func, "id", "") == "publish_serving_event"):
                    continue
                first = node.args[0] if node.args else None
                names = [s.value for s in ast.walk(first) if isinstance(s, ast.Constant)
                         and isinstance(s.value, str)] if first is not None else []
                model_level = names and all(
                    n.startswith(("serving.model.", "serving.version.", "serving.artifact."))
                    for n in names)
                if model_level:
                    continue
                if not {k.arg for k in node.keywords} & {"deployment", "scope"}:
                    missing.append(f"{path.name}:{node.lineno}")
        assert missing == []

    def test_every_runtime_event_names_its_runtime(self):
        missing = []
        for root in ("api/routes", "core/compute", "core/reactions", "services/compute"):
            for path in sorted((REPO / root).glob("*.py")):
                for node in ast.walk(ast.parse(path.read_text())):
                    if not isinstance(node, ast.Call):
                        continue
                    name = getattr(node.func, "attr", getattr(node.func, "id", ""))
                    if name == "publish_runtime_event" and "runtime" not in {
                            k.arg for k in node.keywords}:
                        missing.append(f"{path.name}:{node.lineno}")
        assert missing == []


class TestModelUnhealthy:
    def _row(self, status, runtime_status):
        return {"id": "d1", "status": status, "runtime_id": "r1", "workspace": "acme",
                "project": "p", "slug": "m", "access": "workspace", "owner_id": ALICE,
                "runtime_status": runtime_status, "runtime_message": ""}

    def _follow(self, row):
        from services.serving import reconciler

        sent = []
        deployments = MagicMock()
        deployments.transition.return_value = True
        with patch.object(reconciler, "publish_serving_event",
                          side_effect=lambda t, i, d, **k: sent.append((t, d, k))):
            reconciler._follow_container(deployments, row)
        return sent

    def test_healthy_model_whose_container_stops_is_unhealthy(self):
        sent = self._follow(self._row("healthy", "stopped"))
        assert [t for t, _, _ in sent] == [
            "serving.deployment.status_changed", "serving.deployment.unhealthy"]
        _, data, kwargs = sent[1]
        assert data["status"] == "stopped" and data["previous_status"] == "healthy"
        assert kwargs["deployment"]["access"] == "workspace"

    def test_failed_container_is_unhealthy(self):
        assert self._follow(self._row("healthy", "error"))[1][1]["status"] == "failed"

    def test_recovery_is_not_unhealthy(self):
        assert [t for t, _, _ in self._follow(self._row("stopped", "ready"))] == [
            "serving.deployment.status_changed"]

    def test_stopped_to_failed_is_not_reported_twice(self):
        assert [t for t, _, _ in self._follow(self._row("stopped", "error"))] == [
            "serving.deployment.status_changed"]


# ===========================================================================
# Membership lookup
# ===========================================================================


def _user(*, super_admin=False, service_account=False, email="bob@example.com", uid=None):
    return SimpleNamespace(id=uid or BOB, email=email, is_super_admin=super_admin,
                           is_service_account=service_account)


def _compute(status=200, body=None, exc=None):
    def fake_get(url, headers=None, timeout=None):
        fake_get.calls.append((url, headers))
        if exc is not None:
            raise exc
        return httpx.Response(status, json=body if body is not None else {})
    fake_get.calls = []
    return patch("httpx.get", fake_get), fake_get


HEADERS = {"Authorization": "Bearer t"}


class TestResolveReaderScope:
    def test_super_admin_needs_no_lookup(self):
        p, fake = _compute()
        with p:
            scope = resolve_reader_scope(_user(super_admin=True), HEADERS)
        assert scope.all_workspaces and fake.calls == []

    def test_member(self):
        p, fake = _compute(body={"identity": "member", "workspaces": [
            {"ref": "acme", "name": "Acme"}, {"ref": "Bad Ref"}, "junk"]})
        with p:
            scope = resolve_reader_scope(_user(), HEADERS)
        assert scope == ReaderScope(user_id=BOB, workspaces=frozenset({"acme"}))
        assert fake.calls[0][0].endswith("/foundry/workspaces")
        assert fake.calls[0][1] == HEADERS

    def test_service_account_and_missing_credential_have_no_workspace(self):
        p, fake = _compute()
        with p:
            assert resolve_reader_scope(_user(service_account=True), HEADERS).workspaces == frozenset()
            assert resolve_reader_scope(
                _user(email="svc@service-account.local"), HEADERS).workspaces == frozenset()
            assert resolve_reader_scope(_user(), {}).workspaces == frozenset()
        assert fake.calls == []

    def test_no_identity_is_a_definite_empty_answer(self):
        p, _ = _compute(body={"identity": "none", "workspaces": [],
                              "reason": "this account has no Workspace identity"})
        with p:
            assert resolve_reader_scope(_user(), HEADERS).workspaces == frozenset()

    @pytest.mark.parametrize("kwargs", [
        {"exc": httpx.ConnectError("down")},
        {"exc": httpx.ReadTimeout("slow")},
        {"status": 502, "body": {"detail": "Workspace directory is unavailable"}},
        {"status": 401, "body": {"detail": "Invalid or expired token"}},
        {"status": 200, "body": {"workspaces": "nope"}},
        {"status": 200, "body": ["acme"]},
        {"status": 200, "body": {"identity": "none", "workspaces": [],
                                 "reason": "Workspaces feature is not enabled"}},
    ])
    def test_a_failed_lookup_is_never_an_empty_answer(self, kwargs):
        p, _ = _compute(**kwargs)
        with p, pytest.raises(ScopeUnavailable):
            resolve_reader_scope(_user(), HEADERS)

    def test_feature_off_reason_matches_compute(self):
        from services.compute import foundry_read

        assert event_scope._REASON_FEATURE_OFF == foundry_read.REASON_FEATURE_OFF

    def test_answer_is_reused_for_the_cache_window_only(self):
        p, fake = _compute(body={"identity": "member", "workspaces": [{"ref": "acme"}]})
        clock = [1000.0]
        with p, patch.object(event_scope.time, "monotonic", lambda: clock[0]):
            resolve_reader_scope(_user(), HEADERS)
            clock[0] += event_scope.SCOPE_CACHE_SECONDS - 1
            resolve_reader_scope(_user(), HEADERS)
            assert len(fake.calls) == 1
            clock[0] += 2
            resolve_reader_scope(_user(), HEADERS)
            assert len(fake.calls) == 2

    def test_a_failure_is_not_cached(self):
        p, _ = _compute(exc=httpx.ConnectError("down"))
        with p, pytest.raises(ScopeUnavailable):
            resolve_reader_scope(_user(), HEADERS)
        p, fake = _compute(body={"identity": "member", "workspaces": [{"ref": "acme"}]})
        with p:
            assert resolve_reader_scope(_user(), HEADERS).workspaces == frozenset({"acme"})

    def test_cache_is_per_person(self):
        p, fake = _compute(body={"identity": "member", "workspaces": [{"ref": "acme"}]})
        with p:
            resolve_reader_scope(_user(), HEADERS)
            resolve_reader_scope(_user(uid=ALICE), HEADERS)
        assert len(fake.calls) == 2

    def test_credential_headers(self):
        def req(headers=None, cookies=None, query=None):
            return SimpleNamespace(headers=headers or {}, cookies=cookies or {},
                                   query_params=query or {})
        assert event_scope.credential_headers(req({"authorization": "Bearer a"})) == {
            "Authorization": "Bearer a"}
        assert event_scope.credential_headers(req({"x-api-key": "pk_live_x"})) == {
            "X-API-Key": "pk_live_x"}
        assert event_scope.credential_headers(req(cookies={"sb-access-token": "c"})) == {
            "Authorization": "Bearer c"}
        assert event_scope.credential_headers(req(query={"token": "q"})) == {
            "Authorization": "Bearer q"}
        assert event_scope.credential_headers(req()) == {}


# ===========================================================================
# Read paths
# ===========================================================================


class FakeHub:
    """Just enough EventHub for the routes: one list of entries per stream."""

    def __init__(self, entries):
        self.entries = entries
        self.acked: list[str] = []

    def read(self, stream, last_id="0", count=100):
        return list(self.entries)[:count]

    def subscribe(self, stream, group, consumer, count=10, block_ms=None):
        return list(self.entries)[:count]

    def ack(self, stream, group, *entry_ids):
        self.acked.extend(entry_ids)
        return len(entry_ids)

    # Nothing pending and nothing lost: these tests are about the filter. The
    # delivery mechanics run against a real Valkey in
    # tests/integration/test_event_hub_delivery_valkey.py.
    def note_expired_unread(self, stream, group):
        return 0

    def pending_idle(self, stream, group, min_idle_ms, count=100):
        return []

    def group_stats(self, stream, group):
        return {}

    def has_test_events(self, stream, group):
        return False


def _client(user):
    from api.routes.event_hub import router

    app = FastAPI()
    app.include_router(router)

    @app.middleware("http")
    async def inject_user(request, call_next):
        request.state.user = user
        return await call_next(request)

    return TestClient(app)


def _member_user(uid=BOB):
    return SimpleNamespace(
        id=uid, email="bob@example.com", is_super_admin=False, is_service_account=False,
        effective_permissions=MagicMock(has_access=MagicMock(return_value=True)))


ENTRIES = [
    ("1-0", _fields(ACME)),
    ("2-0", _fields(OTHER)),
    ("3-0", _fields(ACME_PRIVATE)),      # Alice's private deployment
    ("4-0", _fields({})),                # Workspace unknown
]


@pytest.fixture()
def reads():
    """Bob, a member of acme only, with every module grant."""
    hub = FakeHub(ENTRIES)
    membership, fake = _compute(body={"identity": "member", "workspaces": [{"ref": "acme"}]})
    with patch("api.routes.event_hub.is_feature_enabled", return_value=True), \
         patch("core.event_stream_access.has_access", return_value=True), \
         patch("core.event_hub.get_event_hub", return_value=hub), membership:
        yield SimpleNamespace(client=_client(_member_user()), hub=hub, compute=fake)


def _subscription(owner, stream="events:serving", **extra):
    from models.event_subscriptions import DeliveryMethod

    return SimpleNamespace(id=uuid4(), user_id=owner, delivery=DeliveryMethod.CONSUMER_GROUP,
                           streams=[stream], event_types=None, filters={},
                           consumer_group="g", **extra)


class TestPlainRead:
    def test_member_gets_only_their_workspaces_events(self, reads):
        resp = reads.client.get("/event-hub/streams/events:serving/events",
                                headers={"Authorization": "Bearer t"})
        assert resp.status_code == 200
        body = resp.json()
        assert [e["entry_id"] for e in body["events"]] == ["1-0"]
        # The cursor still moves past what was withheld.
        assert body["cursor"] == "4-0"

    def test_firehose_is_filtered_by_origin(self, reads):
        reads.hub.entries = [
            ("1-0", _fields(ACME, origin="events:serving")),
            ("2-0", _fields(OTHER, origin="events:compute")),
            ("3-0", _fields({}, event_type="table.created", origin="events:catalog")),
        ]
        resp = reads.client.get("/event-hub/streams/events:all/events",
                                headers={"Authorization": "Bearer t"})
        assert [e["entry_id"] for e in resp.json()["events"]] == ["1-0", "3-0"]

    def test_membership_outage_delivers_nothing(self, reads):
        down, _ = _compute(exc=httpx.ConnectError("down"))
        with down:
            resp = reads.client.get("/event-hub/streams/events:serving/events",
                                    headers={"Authorization": "Bearer t"})
        assert resp.status_code == 503
        assert "events" not in resp.json()

    def test_no_module_grant_is_refused_before_any_lookup(self, reads):
        with patch("core.event_stream_access.has_access", return_value=False):
            resp = reads.client.get("/event-hub/streams/events:compute/events",
                                    headers={"Authorization": "Bearer t"})
        assert resp.status_code == 403
        assert reads.compute.calls == []

    def test_other_streams_need_no_membership_lookup(self, reads):
        reads.hub.entries = [("1-0", _fields({}, event_type="table.created"))]
        resp = reads.client.get("/event-hub/streams/events:catalog/events")
        assert resp.status_code == 200 and len(resp.json()["events"]) == 1
        assert reads.compute.calls == []


class TestGroupReadIsScoped:
    def _read(self, reads, owner=BOB, stream="events:serving"):
        repo = MagicMock()
        repo.get_subscription_by_group.return_value = _subscription(owner, stream)
        with patch("api.routes.event_hub._get_subscription_repo", return_value=repo):
            return reads.client.post(f"/event-hub/streams/{stream}/groups/g/read?count=100",
                                     headers={"Authorization": "Bearer t"})

    def test_foreign_entries_are_not_delivered_and_not_left_pending(self, reads):
        resp = self._read(reads)
        assert resp.status_code == 200
        assert [e["entry_id"] for e in resp.json()["events"]] == ["1-0"]
        assert sorted(reads.hub.acked) == ["2-0", "3-0", "4-0"]

    def test_membership_outage_consumes_nothing(self, reads):
        reads.hub.subscribe = MagicMock(side_effect=AssertionError("must not read"))
        down, _ = _compute(status=502, body={"detail": "Workspace directory is unavailable"})
        with down:
            assert self._read(reads).status_code == 503
        assert reads.hub.acked == []

    def test_nobody_reads_on_the_owners_behalf(self, reads):
        """A super admin sees every Workspace; reading Alice's group with that
        scope would consume her entries and return more than she may see."""
        hub = FakeHub(ENTRIES)
        hub.subscribe = MagicMock(side_effect=AssertionError("must not read"))
        admin = _member_user(uid=str(uuid4()))
        admin.is_super_admin = True
        repo = MagicMock()
        repo.get_subscription_by_group.return_value = _subscription(ALICE)
        with patch("api.routes.event_hub.is_feature_enabled", return_value=True), \
             patch("core.event_hub.get_event_hub", return_value=hub), \
             patch("api.routes.event_hub._get_subscription_repo", return_value=repo):
            client = _client(admin)
            read = client.post("/event-hub/streams/events:serving/groups/g/read")
            ack = client.post("/event-hub/streams/events:serving/groups/g/ack",
                              json={"entry_ids": ["1-0"]})
        assert read.status_code == 403 and ack.status_code == 403
        assert hub.acked == []


class TestSseFrame:
    def _message(self, stream, fields, entry_id="1-0"):
        return {"type": "message", "channel": f"pubsub:{stream}",
                "data": json.dumps({"entry_id": entry_id, **fields})}

    def test_only_the_readers_workspace_is_sent(self):
        from api.routes.event_hub import _sse_frame

        member = ReaderScope(user_id=BOB, workspaces=frozenset({"acme"}))
        assert _sse_frame(self._message("events:serving", _fields(ACME)), member, None)
        for hidden in (OTHER, ACME_PRIVATE, {}):
            assert _sse_frame(self._message("events:serving", _fields(hidden)), member,
                              None) is None

    def test_firehose_channel(self):
        from api.routes.event_hub import _sse_frame

        member = ReaderScope(user_id=BOB, workspaces=frozenset({"acme"}))
        theirs = self._message("events:all", _fields(OTHER, origin="events:compute"))
        mine = self._message("events:all", _fields(ACME, origin="events:compute"))
        assert _sse_frame(theirs, member, None) is None
        assert _sse_frame(mine, member, None) is not None

    def test_bytes_channel_and_garbage(self):
        from api.routes.event_hub import _sse_frame

        member = ReaderScope(user_id=BOB, workspaces=frozenset({"acme"}))
        message = self._message("events:serving", _fields(OTHER))
        message["channel"] = message["channel"].encode()
        assert _sse_frame(message, member, None) is None
        assert _sse_frame({"type": "message", "channel": "pubsub:events:serving",
                           "data": "not json"}, member, None) is None
        assert _sse_frame({"type": "subscribe"}, member, None) is None

    def test_sse_refuses_to_open_when_membership_is_unknown(self, reads):
        down, _ = _compute(exc=httpx.ConnectError("down"))
        with down:
            resp = reads.client.get("/event-hub/sse?streams=events:serving",
                                    headers={"Authorization": "Bearer t"})
        assert resp.status_code == 503


class TestWebhooks:
    def test_webhook_on_a_scoped_stream_is_refused(self, reads):
        for stream in ("events:serving", "events:compute", "events:all"):
            resp = reads.client.post("/event-hub/subscriptions", json={
                "delivery": "webhook", "streams": [stream],
                "webhook_url": "https://example.com/hook"})
            assert resp.status_code == 400, stream

    def _enqueue(self, stream, owner):
        from core.event_publisher import _enqueue_webhooks

        repo = MagicMock()
        repo.get_webhook_subscriptions_for_stream.return_value = [
            {"id": "s", "user_id": "u", "event_types": None, "filters": {},
             "webhook_url": "https://example.com"}]
        auth_repo = MagicMock()
        auth_repo.get_user.return_value = owner
        env = EventEnvelope(event_type="serving.deployment.failed",
                            subject=Subject(type="model_deployment", identifier="d"),
                            metadata=EventMetadata(module="serving", **ACME))
        with patch("config.settings.get_app_db_uri", return_value="postgresql://t"), \
             patch("core.event_subscription_repository.EventSubscriptionRepository",
                   return_value=repo), \
             patch("core.auth_repository.AuthRepository", return_value=auth_repo), \
             patch("core.event_stream_access.has_access", return_value=True):
            _enqueue_webhooks(stream, "1-0", env)
        return repo.create_webhook_delivery.called

    @pytest.mark.parametrize("stream", ["events:serving", "events:compute"])
    def test_existing_webhook_of_a_member_is_not_fed(self, stream):
        member = SimpleNamespace(is_active=True, is_super_admin=False)
        admin = SimpleNamespace(is_active=True, is_super_admin=True)
        assert self._enqueue(stream, member) is False
        assert self._enqueue(stream, admin) is True


class TestStreamConfiguration:
    def test_both_streams_have_retention(self):
        from core.event_hub import STREAM_RETENTION

        for stream in ("events:serving", "events:compute"):
            assert STREAM_RETENTION[stream].max_length > 0
            assert STREAM_RETENTION[stream].max_age_days > 0

    def test_readable_by_module_grant_but_not_publishable(self):
        from core.event_stream_access import STREAM_PUBLISH_ACCESS, STREAM_READ_ACCESS
        from models.auth import AccessLevel

        for stream in ("events:serving", "events:compute"):
            assert STREAM_READ_ACCESS[stream] == ("workspaces", AccessLevel.READER)
            assert stream not in STREAM_PUBLISH_ACCESS

    def test_never_written_to_the_lake(self):
        from config.settings import NEVER_PERSISTED_STREAMS

        assert {"events:serving", "events:compute"} <= set(NEVER_PERSISTED_STREAMS)


class TestReactionDryRun:
    def test_dry_run_scans_only_what_the_owner_may_see(self):
        from services.compute import reactions

        reaction = MagicMock()
        reaction.match.streams = ["events:serving"]
        hub = MagicMock()
        hub.read_recent.return_value = ENTRIES
        with patch("core.event_hub.get_event_hub", return_value=hub), \
             patch.object(reactions, "matches", return_value=False):
            member = reactions._dry_run(
                reaction, 10, ReaderScope(user_id=BOB, workspaces=frozenset({"acme"})))
            nobody = reactions._dry_run(reaction, 10, None)
        assert member["scanned"] == 1 and nobody["scanned"] == 0


class TestNoReadPathAroundTheRule:
    """The routes hand out stream entries in three places. Each goes through
    entry_visible; a new one that does not should fail here."""

    def test_routes_read_streams_only_where_the_rule_is_applied(self):
        source = (REPO / "api" / "routes" / "event_hub.py").read_text()
        assert source.count("hub.read(") == 1
        for call in ("hub.subscribe(", "hub.autoclaim(", "hub.read_recent(", "hub.claim(",
                     "hub.dead_letter_read(", "xrange", "xread"):
            assert call not in source, call
        read_route = source[source.index("def read_stream_events"):source.index("# Subscriptions")]
        assert "entry_visible(stream_name, fields, scope)" in read_route
        assert "_sse_frame(message, live_scope, type_filter)" in source

    def test_delivery_module_filters_everything_it_returns(self):
        source = (REPO / "core" / "event_delivery.py").read_text()
        # New and redelivered entries: one gate. Dead letters: the rule itself.
        assert source.count("events.append(payload)") == 2
        assert source.count("payload = _deliverable(stream, entry_id, fields, scope, subscription)") == 2
        assert "if not entry_visible(stream, fields, scope):" in source[source.index("def _deliverable"):]
        assert "if not entry_visible(stream, fields, scope):" in source[source.index("def read_dead_letters"):]
