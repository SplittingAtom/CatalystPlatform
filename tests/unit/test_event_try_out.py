"""Catalog, filter trial and test event over HTTP (CAT-398 ac-2 to ac-4).

What matters here is who may do what, and that an answer about other people's
events is the same as no such events. How a test event waits, is redelivered
and acknowledged runs on a real Valkey in
``tests/integration/test_event_hub_delivery_valkey.py``.
"""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import httpx
import pytest

from core import event_scope, event_test_delivery
from core.event_catalog import EVENT_CATALOG, sample_envelope
from core.event_scope import event_scope as make_scope
from models.event_subscriptions import DeliveryMethod
from models.events import EventEnvelope, EventMetadata, Subject
from tests.unit.test_event_workspace_scope import _client, _compute, _member_user

BOB = str(uuid4())
ALICE = str(uuid4())
AUTH = {"Authorization": "Bearer t"}
NOW = int(time.time() * 1000)


class _Hub:
    def __init__(self):
        self.streams: dict[str, list] = {}
        self.queued: list = []
        self.down = False
        self.rate = 0

    def add(self, stream, minutes_ago, event_type, scope=None, identifier="d1", origin=None):
        env = EventEnvelope(event_type=event_type, subject=Subject(type="model_deployment", identifier=identifier),
                            metadata=EventMetadata(**(scope or {})))
        fields = env.to_stream_dict()
        if origin:
            fields["stream"] = origin
        entries = self.streams.setdefault(stream, [])
        entries.append((f"{NOW - minutes_ago * 60_000}-{len(entries)}", fields))
        entries.sort(key=lambda e: int(e[0].split("-")[0]), reverse=True)

    def read_before(self, stream, before=None, count=500):
        if self.down:
            return None
        entries = self.streams.get(stream, [])
        if before:
            entries = entries[[e[0] for e in entries].index(before) + 1:]
        return entries[:count]

    def rate_incr(self, key, window):
        self.rate += 1
        return self.rate

    def add_test_event(self, stream, group, event):
        if self.down:
            return None
        self.queued.append((stream, group, event))
        return "1-0"

    def __getattr__(self, name):  # publish, publish_and_fanout, ack ...
        raise AssertionError(f"must not call hub.{name}")


@pytest.fixture()
def api():
    event_scope.reset_scope_cache()
    hub = _Hub()
    repo = MagicMock()
    user = _member_user(BOB)
    membership, _ = _compute(body={"identity": "member", "workspaces": [{"ref": "acme"}]})
    with patch("api.routes.event_hub.is_feature_enabled", return_value=True), \
         patch("core.event_stream_access.has_access", return_value=True) as grant, \
         patch("core.event_hub.get_event_hub", return_value=hub), \
         patch("api.routes.event_hub._get_subscription_repo", return_value=repo), membership:
        yield SimpleNamespace(client=_client(user), hub=hub, repo=repo, user=user, grant=grant)
    event_scope.reset_scope_cache()


# ===========================================================================
# ac-2: the catalog
# ===========================================================================


class TestCatalog:
    def test_lists_every_type_without_the_long_parts(self, api):
        body = api.client.get("/event-hub/catalog").json()
        assert {e["event_type"] for e in body["event_types"]} == set(EVENT_CATALOG)
        assert body["total"] == len(EVENT_CATALOG)
        assert "sample" not in body["event_types"][0] and body["event_types"][0]["description"]

    def test_one_type_has_schema_and_sample(self, api):
        body = api.client.get("/event-hub/catalog?event_type=compute.application.failed").json()
        [entry] = body["event_types"]
        assert entry["data_schema"]["properties"]["reason"]["type"] == "string"
        assert entry["sample"]["data"]["reason"]

    def test_by_stream_and_unknown_type(self, api):
        body = api.client.get("/event-hub/catalog?stream=events:query&detail=true").json()
        assert {e["event_type"] for e in body["event_types"]} == {"query.executed", "query.failed"}
        assert all(e["sample"] for e in body["event_types"])
        assert api.client.get("/event-hub/catalog?event_type=nope").status_code == 404

    def test_says_which_streams_the_caller_cannot_read(self, api):
        api.grant.return_value = False
        body = api.client.get("/event-hub/catalog?stream=events:auth").json()
        assert body["event_types"] and not any(e["can_read"] for e in body["event_types"])


# ===========================================================================
# ac-3: the filter trial
# ===========================================================================


class TestFilterTrial:
    def _try(self, api, **body):
        return api.client.post("/event-hub/filter-trial", headers=AUTH,
                               json={"streams": ["events:serving"], **body})

    def test_matches_are_those_a_subscription_would_get(self, api):
        api.hub.add("events:serving", 5, "serving.deployment.failed", make_scope("acme", ALICE, False), "a")
        api.hub.add("events:serving", 4, "serving.deployment.failed", make_scope("acme", ALICE, False), "b")
        api.hub.add("events:serving", 3, "serving.deployment.deployed", make_scope("acme", ALICE, False), "a")
        api.hub.add("events:serving", 60 * 30, "serving.deployment.failed", make_scope("acme", ALICE, False), "a")
        body = self._try(api, event_types=["serving.deployment.failed"],
                         filters={"subject_identifier": "a"}).json()
        assert (body["considered"], body["matched"]) == (3, 1)     # the fourth is older than a day
        assert [e["subject"]["identifier"] for e in body["events"]] == ["a"]
        assert self._try(api, hours=48).json()["matched"] == 4

    def test_the_answer_is_the_same_whether_or_not_others_have_events(self, api):
        api.hub.add("events:serving", 5, "serving.deployment.failed", make_scope("acme", ALICE, False))
        before = self._try(api).json()
        assert before["matched"] == 1
        for n in range(1200):        # more than two pages, newer and older
            api.hub.add("events:serving", 1 + n % 9, "serving.deployment.failed", [
                make_scope("other", ALICE, False), make_scope("acme", ALICE, True), {}][n % 3])
        assert self._try(api).json() == before

    def test_others_events_do_not_reach_the_limit(self, api, monkeypatch):
        monkeypatch.setattr(event_test_delivery, "TRIAL_MAX_EVENTS", 2)
        for n in range(50):
            api.hub.add("events:serving", 1, "x", make_scope("other", ALICE, False))
        api.hub.add("events:serving", 5, "x", make_scope("acme", ALICE, False))
        api.hub.add("events:serving", 6, "x", make_scope("acme", ALICE, False))
        assert self._try(api).json()["streams"][0] == {
            "stream": "events:serving", "considered": 2, "matched": 2, "complete": True}
        api.hub.add("events:serving", 7, "x", make_scope("acme", ALICE, False))
        assert self._try(api).json()["streams"][0]["complete"] is False

    def test_the_firehose_is_scoped_too(self, api):
        api.hub.add("events:all", 1, "x", make_scope("other", ALICE, False), origin="events:compute")
        api.hub.add("events:all", 1, "x", make_scope("acme", ALICE, False), origin="events:compute")
        body = self._try(api, streams=["events:all"]).json()
        assert (body["considered"], body["matched"]) == (1, 1)

    @pytest.mark.parametrize("outage", [
        {"exc": httpx.ConnectError("down")}, {"status": 502, "body": {}}])
    def test_unknown_membership_answers_nothing(self, api, outage):
        event_scope.reset_scope_cache()
        api.hub.add("events:serving", 1, "x", make_scope("acme", ALICE, False))
        with _compute(**outage)[0]:
            resp = self._try(api)
        assert resp.status_code == 503 and "matched" not in resp.json()

    def test_stream_access_is_required(self, api):
        api.grant.return_value = False
        assert self._try(api, streams=["events:auth"]).status_code == 403

    def test_an_outage_is_not_no_matches(self, api):
        api.hub.down = True
        assert self._try(api).status_code == 503

    def test_bad_filter_is_refused(self, api):
        assert self._try(api, filters={"nope": "x"}).status_code == 422

    def test_too_many_are_refused(self, api):
        api.hub.rate = 30
        assert self._try(api).status_code == 429


# ===========================================================================
# ac-4: the test event
# ===========================================================================


def _sub(owner=BOB, delivery=DeliveryMethod.CONSUMER_GROUP, streams=("events:serving",), **kw):
    return SimpleNamespace(**{
        "id": uuid4(), "user_id": owner, "delivery": delivery, "streams": list(streams),
        "event_types": None, "filters": {}, "consumer_group": "kaiju", "is_active": True, **kw})


class TestTestEvent:
    def _send(self, api, sub, event_type="serving.deployment.failed"):
        api.repo.get_subscription.return_value = sub
        return api.client.post(f"/event-hub/subscriptions/{uuid4()}/test", headers=AUTH,
                               json={"event_type": event_type})

    def _refused(self, api, resp, status):
        assert resp.status_code == status, resp.text
        assert api.hub.queued == []
        api.repo.create_webhook_delivery.assert_not_called()

    def test_goes_to_the_group_only_and_is_marked(self, api):
        resp = self._send(api, _sub())
        assert resp.status_code == 200, resp.text
        [(stream, group, event)] = api.hub.queued     # _Hub refuses every publish call
        assert (stream, group) == ("events:serving", "kaiju")
        assert event.metadata.test is True
        assert (event.actor.id, event.metadata.owner_id) == (BOB, BOB)
        assert event.data == sample_envelope(EVENT_CATALOG["serving.deployment.failed"]).data
        body = resp.json()
        assert body["entry_id"] == "test:1-0" and body["passes_filters"] is True
        api.repo.create_webhook_delivery.assert_not_called()

    def test_goes_to_the_webhook_only_and_is_marked(self, api):
        sub = _sub(delivery=DeliveryMethod.WEBHOOK, streams=["events:query"])
        assert self._send(api, sub, "query.failed").status_code == 200
        assert api.hub.queued == []
        kw = api.repo.create_webhook_delivery.call_args.kwargs
        assert kw["subscription_id"] == sub.id
        assert kw["event_id"].startswith("test:") and len(kw["event_id"]) <= 50   # VARCHAR(50)
        assert kw["payload"]["metadata"]["test"] is True

    @pytest.mark.parametrize("super_admin", [False, True])
    def test_only_the_owner_may(self, api, super_admin):
        api.user.is_super_admin = super_admin
        self._refused(api, self._send(api, _sub(owner=ALICE)), 404)
        self._refused(api, self._send(api, None), 404)

    def test_a_webhook_on_a_workspace_stream_is_not_fed(self, api):
        """Real events of these streams reach super admins' webhooks only."""
        with patch("core.event_publisher._owner_access_checker", return_value=lambda _u: False):
            self._refused(api, self._send(api, _sub(delivery=DeliveryMethod.WEBHOOK)), 403)

    @pytest.mark.parametrize("sub,event_type,status", [
        (_sub(is_active=False), "serving.deployment.failed", 409),
        (_sub(delivery=DeliveryMethod.SSE), "serving.deployment.failed", 400),
        (_sub(), "not.a.type", 404),
        (_sub(), "query.failed", 400),                                     # another stream
        (_sub(event_types=["serving.key.created"]), "serving.deployment.failed", 400),
        (_sub(streams=["events:compute"]), "compute.envvar.created", 400),  # super admins only
        (_sub(streams=["events:all"], delivery=DeliveryMethod.WEBHOOK), "query.failed", 400),
    ])
    def test_what_would_never_arrive_is_refused(self, api, sub, event_type, status):
        self._refused(api, self._send(api, sub, event_type), status)

    def test_firehose_group_receives_it_there(self, api):
        assert self._send(api, _sub(streams=["events:all"])).status_code == 200
        assert api.hub.queued[0][0] == "events:all"

    def test_a_filter_that_does_not_match_is_reported(self, api):
        resp = self._send(api, _sub(filters={"subject_identifier": "mine-*"}))
        assert resp.json()["passes_filters"] is False and len(api.hub.queued) == 1

    def test_lost_access_and_unknown_membership_refuse(self, api):
        api.grant.return_value = False
        self._refused(api, self._send(api, _sub()), 403)
        api.grant.return_value = True
        event_scope.reset_scope_cache()
        with _compute(exc=httpx.ConnectError("down"))[0]:
            self._refused(api, self._send(api, _sub()), 503)

    def test_limits_and_outage(self, api):
        api.hub.down = True
        assert self._send(api, _sub()).status_code == 503
        api.hub.down, api.hub.rate = False, 20
        self._refused(api, self._send(api, _sub()), 429)


@pytest.mark.parametrize("test,header", [(True, "true"), (False, None)])
def test_webhook_request_says_it_is_a_test(test, header):
    from core import webhook_delivery_worker as worker

    http = MagicMock()
    http.__enter__ = MagicMock(return_value=http)
    http.__exit__ = MagicMock(return_value=False)
    http.post.return_value = MagicMock(status_code=200)
    delivery = {"id": uuid4(), "webhook_url": "https://example.com/hook", "webhook_secret": "",
                "payload": {"metadata": {"test": test}}, "event_type": "query.failed",
                "event_id": "test:1", "attempts": 0}
    with patch("httpx.Client", return_value=http), \
         patch("config.settings.get_app_db_uri", return_value="postgresql://test"), \
         patch("core.event_subscription_repository.EventSubscriptionRepository"):
        worker._deliver_single(delivery)
    assert http.post.call_args.kwargs["headers"].get("X-Event-Test") == header
