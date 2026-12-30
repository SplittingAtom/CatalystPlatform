"""Consumer-group delivery on a real Valkey (CAT-397, and CAT-396 inside a group).

Pending lists, claims, delivery counters, trimming and the server's lag
fields are the server's behaviour; a fake would only test the fake. Runs only
when ``EVENT_HUB_TEST_VALKEY_URL`` points at a throwaway Valkey or Redis
(the whole database is flushed), for example::

    docker run -d --rm -p 127.0.0.1:26379:6379 valkey/valkey:7.2-alpine
    EVENT_HUB_TEST_VALKEY_URL=redis://127.0.0.1:26379/0 pytest \\
        tests/integration/test_event_hub_delivery_valkey.py
"""

from __future__ import annotations

import os
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

URL = os.getenv("EVENT_HUB_TEST_VALKEY_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="EVENT_HUB_TEST_VALKEY_URL not set")

from core import event_delivery  # noqa: E402
from core.event_hub import EventHub  # noqa: E402
from core.event_scope import ReaderScope, event_scope  # noqa: E402
from models.events import EventEnvelope, EventMetadata, Subject  # noqa: E402

STREAM = "events:serving"
GROUP = "kaiju"
ALICE, BOB = str(uuid4()), str(uuid4())
SUB = SimpleNamespace(event_types=None, filters={})
ADMIN = ReaderScope(user_id="root", all_workspaces=True)
IDLE_MS = 150


@pytest.fixture()
def hub():
    import redis

    client = redis.Redis.from_url(URL, decode_responses=True)
    client.flushdb()
    yield EventHub(SimpleNamespace(client=client, is_available=lambda: True, close=lambda: None))
    client.flushdb()
    client.close()


def _raw(hub):
    return hub._valkey.client


def _publish(hub, workspace="acme", *, private=False, owner=ALICE, event_type="serving.deployment.failed"):
    env = EventEnvelope(
        event_type=event_type, source="serving",
        subject=Subject(type="model_deployment", identifier="d1"),
        data={"workspace": workspace},
        metadata=EventMetadata(module="serving", **event_scope(workspace, owner, private)),
    )
    return _raw(hub).xadd(STREAM, env.to_stream_dict())


def _read(hub, scope=ADMIN, *, count=10, consumer="c1", idle_ms=IDLE_MS, limit=None, sub=SUB):
    patches = [patch.object(event_delivery, "redeliver_after_seconds", lambda: 60)]
    if limit is not None:
        patches.append(patch.object(event_delivery, "max_deliveries", lambda: limit))
    # redeliver_after is in seconds in the API; the tests need milliseconds.
    real_pending, real_claim = hub.pending_idle, hub.claim
    with patch.object(hub, "pending_idle",
                      lambda s, g, _ms, c=100: real_pending(s, g, idle_ms, c)), \
         patch.object(hub, "claim",
                      lambda s, g, c, _ms, ids, justid=False: real_claim(
                          s, g, c, idle_ms, ids, justid=justid)):
        for p in patches:
            p.start()
        try:
            return event_delivery.read_group(
                hub, STREAM, GROUP, consumer, count=count, scope=scope, subscription=sub)
        finally:
            for p in patches:
                p.stop()


def _ids(result):
    return [e["entry_id"] for e in result["events"]]


def _pending(hub):
    return [p["message_id"] for p in _raw(hub).xpending_range(STREAM, GROUP, "-", "+", 1000)]


def _wait():
    time.sleep(IDLE_MS / 1000 + 0.08)


# ===========================================================================
# CAT-397 ac-1, ac-2: redelivery with a stable id and a counter
# ===========================================================================


def test_unacknowledged_event_is_delivered_again_after_the_set_time(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    entry = _publish(hub)

    first = _read(hub)
    assert _ids(first) == [entry]
    assert first["events"][0]["delivery_count"] == 1
    assert first["events"][0]["redelivered"] is False

    # The subscriber crashed here. Before the time is up: nothing again.
    assert _read(hub)["events"] == []

    _wait()
    second = _read(hub)
    assert _ids(second) == [entry], "same id: the key to drop duplicates by"
    assert second["events"][0]["delivery_count"] == 2
    assert second["events"][0]["redelivered"] is True
    assert second["redelivered"] == 1
    assert second["events"][0]["event_type"] == first["events"][0]["event_type"]


def test_acknowledged_event_is_never_delivered_again(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    entry = _publish(hub)
    assert _ids(_read(hub)) == [entry]
    assert hub.ack(STREAM, GROUP, entry) == 1
    _wait()
    assert _read(hub)["events"] == []
    assert _pending(hub) == []


def test_redelivery_goes_to_whichever_consumer_asks(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    entry = _publish(hub)
    _read(hub, consumer="crashed-instance")
    _wait()
    again = _read(hub, consumer="new-instance")
    assert _ids(again) == [entry]
    owner = _raw(hub).xpending_range(STREAM, GROUP, "-", "+", 10)[0]["consumer"]
    assert owner == "new-instance"


def test_two_readers_do_not_both_get_a_redelivery(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    entry = _publish(hub)
    _read(hub)
    _wait()
    assert _ids(_read(hub, consumer="a")) == [entry]
    assert _read(hub, consumer="b")["events"] == []      # idle time was reset by "a"


def test_redeliveries_come_before_new_entries_and_respect_count(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    old = [_publish(hub) for _ in range(3)]
    assert _ids(_read(hub)) == old
    new = [_publish(hub) for _ in range(3)]
    _wait()
    result = _read(hub, count=4)
    assert _ids(result) == old + new[:1]
    assert result["has_more"] is True
    assert [e["delivery_count"] for e in result["events"]] == [2, 2, 2, 1]


# ===========================================================================
# Poison handling: dead letters, never a silent drop
# ===========================================================================


def test_entry_delivered_too_often_becomes_a_dead_letter(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    entry = _publish(hub)
    for expected in (1, 2, 3):
        result = _read(hub, limit=3)
        assert [e["delivery_count"] for e in result["events"]] == [expected]
        _wait()

    result = _read(hub, limit=3)
    assert result["events"] == [] and result["dead_lettered"] == 1
    assert _pending(hub) == [], "a dead letter is no longer pending"

    dead = event_delivery.read_dead_letters(hub, STREAM, GROUP, count=10, scope=ADMIN)
    assert [d["entry_id"] for d in dead] == [entry]
    assert dead[0]["delivery_count"] == 3 and dead[0]["dead_lettered_at"]
    assert dead[0]["event_type"] == "serving.deployment.failed"
    assert "dlq_entry_id" not in str(dead[0])

    status = event_delivery.group_status(hub, STREAM, GROUP)
    assert status["dead_letter"] == {"count": 1, "total": 1, "dropped": 0}

    # It stays until the subscriber discards it, and is never delivered again.
    _wait()
    assert _read(hub, limit=3)["events"] == []
    assert hub.dead_letter_remove(STREAM, GROUP, [dead[0]["dead_letter_id"]]) == 1
    assert event_delivery.read_dead_letters(hub, STREAM, GROUP, count=10, scope=ADMIN) == []
    assert event_delivery.group_status(hub, STREAM, GROUP)["dead_letter"] == {
        "count": 0, "total": 1, "dropped": 0}


def test_dead_letters_follow_the_workspace_rule(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    _publish(hub, "acme")
    _read(hub, limit=1)
    _wait()
    assert _read(hub, limit=1)["dead_lettered"] == 1
    outsider = ReaderScope(user_id=BOB, workspaces=frozenset({"other"}))
    member = ReaderScope(user_id=BOB, workspaces=frozenset({"acme"}))
    assert event_delivery.read_dead_letters(hub, STREAM, GROUP, count=10, scope=outsider) == []
    assert len(event_delivery.read_dead_letters(hub, STREAM, GROUP, count=10, scope=member)) == 1


def test_deleting_the_group_state_removes_dead_letters_and_counters(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    _publish(hub)
    _read(hub, limit=1)
    _wait()
    _read(hub, limit=1)
    assert _raw(hub).exists(hub.dead_letter_key(STREAM, GROUP))
    hub.delete_group_state(STREAM, GROUP)
    assert not _raw(hub).exists(hub.dead_letter_key(STREAM, GROUP), hub.group_stats_key(STREAM, GROUP))


# ===========================================================================
# CAT-396 inside a group: filtered entries are neither delivered nor pending
# ===========================================================================


def test_foreign_entries_are_acknowledged_for_the_reader_not_left_pending(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    mine = _publish(hub, "acme")
    _publish(hub, "other")
    _publish(hub, "acme", private=True, owner=ALICE)        # Alice's, not Bob's
    _raw(hub).xadd(STREAM, {"event_type": "x", "metadata": "{}", "subject": "{}"})  # no Workspace
    bob = ReaderScope(user_id=BOB, workspaces=frozenset({"acme"}))

    result = _read(hub, bob)
    assert _ids(result) == [mine]
    assert result["filtered"] == 3
    assert _pending(hub) == [mine], "only what was delivered is pending"

    _wait()
    again = _read(hub, bob)
    assert _ids(again) == [mine], "a filtered entry is never redelivered"


def test_private_event_reaches_its_owner(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    entry = _publish(hub, "acme", private=True, owner=ALICE)
    alice = ReaderScope(user_id=ALICE, workspaces=frozenset({"acme"}))
    assert _ids(_read(hub, alice)) == [entry]


def test_reader_who_lost_the_workspace_gets_no_redelivery(hub):
    """Membership is checked on every read, redeliveries included."""
    hub.create_tracked_consumer_group(STREAM, GROUP)
    entry = _publish(hub, "acme")
    member = ReaderScope(user_id=BOB, workspaces=frozenset({"acme"}))
    assert _ids(_read(hub, member)) == [entry]
    _wait()
    removed = ReaderScope(user_id=BOB, workspaces=frozenset())
    result = _read(hub, removed)
    assert result["events"] == [] and result["filtered"] == 1
    assert _pending(hub) == []


def test_a_read_scans_past_other_workspaces_to_find_the_readers_events(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    for _ in range(40):
        _publish(hub, "other")
    mine = _publish(hub, "acme")
    bob = ReaderScope(user_id=BOB, workspaces=frozenset({"acme"}))
    result = _read(hub, bob, count=5)
    assert _ids(result) == [mine] and result["filtered"] == 40
    assert result["has_more"] is False


def test_scan_budget_bounds_one_read(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    for _ in range(30):
        _publish(hub, "other")
    mine = _publish(hub, "acme")
    bob = ReaderScope(user_id=BOB, workspaces=frozenset({"acme"}))
    with patch.object(event_delivery, "SCAN_LIMIT", 20):
        first = _read(hub, bob, count=10)
        assert first["events"] == [] and first["has_more"] is True
        second = _read(hub, bob, count=10)
    assert _ids(second) == [mine]


def test_subscription_filters_still_apply(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    _publish(hub, event_type="serving.deployment.deployed")
    wanted = _publish(hub, event_type="serving.deployment.unhealthy")
    sub = SimpleNamespace(event_types=["serving.deployment.unhealthy"], filters={})
    result = _read(hub, sub=sub)
    assert _ids(result) == [wanted] and result["filtered"] == 1
    assert _pending(hub) == [wanted]


# ===========================================================================
# CAT-397 ac-4: lag, and entries that expired
# ===========================================================================


def test_status_reports_undelivered_and_pending(hub):
    for _ in range(3):
        _publish(hub)                       # before the group: not its business
    hub.create_tracked_consumer_group(STREAM, GROUP)
    status = event_delivery.group_status(hub, STREAM, GROUP)
    assert (status["undelivered"], status["pending"], status["behind_ms"]) == (0, 0, 0)
    assert status["expired"] == {"tracked": True, "unread": 0, "pending": 0, "any": False,
                                 "last_at": None}

    for _ in range(5):
        _publish(hub)
    _read(hub, count=2)
    status = event_delivery.group_status(hub, STREAM, GROUP)
    assert status["undelivered"] == 3 and status["undelivered_exact"] is True
    assert status["pending"] == 2 and status["consumers"] == 1
    assert status["oldest_pending_age_ms"] is not None
    assert status["stream_length"] == 8
    assert status["first_entry_id"] and status["last_entry_id"]


def test_entries_trimmed_before_the_group_read_them_are_reported(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    ids = [_publish(hub) for _ in range(10)]
    assert _ids(_read(hub, count=3)) == ids[:3]
    hub.ack(STREAM, GROUP, *ids[:3])

    # Retention removes 3 entries the group never read (ids[3:6]).
    _raw(hub).xtrim(STREAM, maxlen=4, approximate=False)

    status = event_delivery.group_status(hub, STREAM, GROUP)
    assert status["expired"]["unread"] == 3 and status["expired"]["any"] is True
    assert status["expired"]["last_at"]
    assert status["undelivered"] == 4

    result = _read(hub, count=10)
    assert _ids(result) == ids[6:]
    # Counted once, though both the status call and the read looked.
    assert result["expired"]["unread"] == 3 and result["expired"]["last_at"]
    status = event_delivery.group_status(hub, STREAM, GROUP)
    assert status["expired"]["unread"] == 3
    assert status["undelivered"] == 0

    # A second, later loss adds to the counter.
    more = [_publish(hub) for _ in range(5)]
    _raw(hub).xtrim(STREAM, maxlen=2, approximate=False)
    result = _read(hub, count=10)
    assert result["expired"]["unread"] == 6 and _ids(result) == more[3:]
    assert event_delivery.group_status(hub, STREAM, GROUP)["expired"]["unread"] == 6


def test_no_false_alarm_when_only_delivered_entries_are_trimmed(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    ids = [_publish(hub) for _ in range(6)]
    _read(hub, count=6)
    hub.ack(STREAM, GROUP, *ids)
    _raw(hub).xtrim(STREAM, maxlen=1, approximate=False)
    _publish(hub)
    status = event_delivery.group_status(hub, STREAM, GROUP)
    assert status["expired"]["unread"] == 0 and status["undelivered"] == 1
    assert _read(hub)["expired"] == {"unread": 0, "pending": 0, "last_at": None}


def test_whole_stream_trimmed_away_is_reported(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    for _ in range(4):
        _publish(hub)
    _raw(hub).xtrim(STREAM, maxlen=0, approximate=False)
    assert event_delivery.group_status(hub, STREAM, GROUP)["expired"]["unread"] == 4


def _publish_aged(hub, days, stream=STREAM):
    """An entry as it would be had it been published ``days`` ago."""
    ms = int((time.time() - days * 86_400) * 1000)
    fields = EventEnvelope(
        event_type="x.y", source="test", subject=Subject(type="t", identifier="i"),
        data={}, metadata=EventMetadata(module="serving")).to_stream_dict()
    return _raw(hub).xadd(stream, fields, id=f"{ms}-*")


def _trim(hub):
    """The background trimmer's pass, with the age flag off as by default."""
    with patch("config.settings.is_feature_enabled", return_value=False):
        return hub.trim_streams()


def _stream_ids(hub, stream=STREAM):
    return [i for i, _ in _raw(hub).xrange(stream)]


@pytest.mark.parametrize("stream", ["events:serving", "events:compute"])
def test_quiet_foundry_stream_keeps_nothing_older_than_its_limit(hub, stream):
    """Few entries, all in one node: an approximate trim would keep them all."""
    for days in (43, 20, 14.1):
        _publish_aged(hub, days, stream)
    kept = [_publish_aged(hub, days, stream) for days in (13.9, 1)]
    others = {}
    for other in ("events:catalog", "events:auth", "events:ingestion", "events:all"):
        others[other] = [_publish_aged(hub, days, other) for days in (400, 43, 1)]

    assert _trim(hub) == {stream: 3}
    assert _stream_ids(hub, stream) == kept
    assert {s: _stream_ids(hub, s) for s in others} == others
    assert _trim(hub) == {}


def test_entries_that_age_out_unread_are_counted_and_the_group_goes_on(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    for days in (43, 20, 15):
        _publish_aged(hub, days)
    kept = _publish_aged(hub, 2)
    _trim(hub)
    result = _read(hub)
    assert _ids(result) == [kept] and result["expired"]["unread"] == 3
    assert event_delivery.group_status(hub, STREAM, GROUP)["undelivered"] == 0


def test_losses_are_counted_in_full_while_the_group_does_not_move(hub):
    """A few entries expire at every pass. A subscriber that is away stays at
    one position, and each status call sees a larger loss from it."""
    hub.create_tracked_consumer_group(STREAM, GROUP)
    for _ in range(10):
        _publish(hub)
    for left, lost in ((8, 2), (8, 2), (5, 5), (0, 10)):
        _raw(hub).xtrim(STREAM, maxlen=left, approximate=False)
        assert event_delivery.group_status(hub, STREAM, GROUP)["expired"]["unread"] == lost
    entry = _publish(hub)
    result = _read(hub)
    assert _ids(result) == [entry] and result["expired"]["unread"] == 10


def test_unacknowledged_entry_that_ages_out_is_counted(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    old = _publish_aged(hub, 14.1)
    assert _ids(_read(hub)) == [old]
    _trim(hub)
    _wait()
    result = _read(hub)
    assert result["events"] == [] and result["expired"]["pending"] == 1
    assert _pending(hub) == []


def test_pending_entry_trimmed_before_redelivery_is_reported_not_lost_silently(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    entry = _publish(hub)
    assert _ids(_read(hub)) == [entry]
    for _ in range(3):
        _publish(hub)
    _raw(hub).xtrim(STREAM, maxlen=2, approximate=False)     # the unacked entry is gone
    _wait()
    result = _read(hub, count=1)
    assert entry not in _ids(result)
    assert result["expired"]["pending"] == 1
    status = event_delivery.group_status(hub, STREAM, GROUP)
    assert status["expired"]["pending"] == 1 and status["expired"]["any"] is True
    assert entry not in _pending(hub)


def test_group_created_the_old_way_says_it_cannot_tell_yet(hub):
    _publish(hub)
    hub.create_consumer_group(STREAM, GROUP, start_id="$")     # no ENTRIESREAD
    for _ in range(4):
        _publish(hub)
    _read(hub, count=1)
    status = event_delivery.group_status(hub, STREAM, GROUP)
    assert status["expired"]["tracked"] is False
    # Valkey reports no lag here; the count comes from the stream itself.
    assert status["undelivered"] == 3 and status["undelivered_exact"] is True
    # Reading to the end gives the group a usable position.
    _read(hub, count=10)
    assert event_delivery.group_status(hub, STREAM, GROUP)["expired"]["tracked"] is True


def test_tracked_group_on_a_stream_that_does_not_exist_yet(hub):
    assert hub.create_tracked_consumer_group("events:compute", GROUP) is True
    assert hub.create_tracked_consumer_group("events:compute", GROUP) is True   # idempotent
    row = hub.group_info("events:compute", GROUP)
    assert row["entries-read"] == 0 and row["lag"] == 0


def test_status_of_unknown_group_is_none(hub):
    _publish(hub)
    assert event_delivery.group_status(hub, STREAM, "nope") is None


# ===========================================================================
# Through the HTTP routes
# ===========================================================================


def _client(user):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes.event_hub import router

    app = FastAPI()
    app.include_router(router)

    @app.middleware("http")
    async def inject_user(request, call_next):
        request.state.user = user
        return await call_next(request)

    return TestClient(app)


def test_http_read_ack_status_and_dead_letter(hub):
    owner = SimpleNamespace(
        id=uuid4(), email="root@example.com", is_super_admin=True, is_service_account=False,
        effective_permissions=MagicMock(has_access=MagicMock(return_value=True)))
    from models.event_subscriptions import DeliveryMethod

    sub = SimpleNamespace(id=uuid4(), user_id=owner.id, delivery=DeliveryMethod.CONSUMER_GROUP,
                          streams=[STREAM], event_types=None, filters={}, consumer_group=GROUP)
    repo = MagicMock()
    repo.get_subscription_by_group.return_value = sub
    hub.create_tracked_consumer_group(STREAM, GROUP)
    entry = _publish(hub)
    base = f"/event-hub/streams/{STREAM}/groups/{GROUP}"

    with patch("api.routes.event_hub.is_feature_enabled", return_value=True), \
         patch("core.event_hub.get_event_hub", return_value=hub), \
         patch("api.routes.event_hub._get_subscription_repo", return_value=repo), \
         patch.object(event_delivery, "MIN_REDELIVER_AFTER_SECONDS", 0), \
         patch.object(event_delivery, "max_deliveries", lambda: 2):
        client = _client(owner)
        first = client.post(f"{base}/read").json()
        assert [e["entry_id"] for e in first["events"]] == [entry]
        assert first["redeliver_after_seconds"] == 60 and first["max_deliveries"] == 2

        assert client.post(f"{base}/read?redeliver_after_seconds=4").status_code == 422
        assert client.get(f"{base}/status").json()["pending"] == 1

        # Redelivered once (count 2 = the maximum), then dead-lettered.
        with patch.object(event_delivery, "redeliver_after_seconds", lambda: 0):
            second = client.post(f"{base}/read").json()
            assert second["events"][0]["delivery_count"] == 2
            third = client.post(f"{base}/read").json()
        assert third["events"] == [] and third["dead_lettered"] == 1

        dead = client.get(f"{base}/dead-letter").json()["events"]
        assert [d["entry_id"] for d in dead] == [entry]
        status = client.get(f"{base}/status").json()
        assert status["pending"] == 0 and status["dead_letter"]["count"] == 1
        removed = client.post(f"{base}/dead-letter/ack",
                              json={"entry_ids": [dead[0]["dead_letter_id"]]}).json()
        assert removed["removed"] == 1

        # A new event, acknowledged over HTTP, is not delivered again.
        entry2 = _publish(hub)
        assert [e["entry_id"] for e in client.post(f"{base}/read").json()["events"]] == [entry2]
        assert client.post(f"{base}/ack", json={"entry_ids": [entry2]}).json()["acknowledged"] == 1
        with patch.object(event_delivery, "redeliver_after_seconds", lambda: 0):
            assert client.post(f"{base}/read").json()["events"] == []


# ===========================================================================
# CAT-398 ac-4: a test event waits for one group, off every stream
# ===========================================================================


def _send_test(hub, group=GROUP):
    from core.event_catalog import EVENT_CATALOG
    from core.event_test_delivery import build_test_event, send_test_event
    from models.event_subscriptions import DeliveryMethod

    sub = SimpleNamespace(id=uuid4(), delivery=DeliveryMethod.CONSUMER_GROUP, consumer_group=group)
    event = build_test_event(EVENT_CATALOG["serving.deployment.failed"], ALICE, "alice@example.com")
    return send_test_event(hub, None, sub, STREAM, event)


def test_test_event_reaches_one_group_and_no_stream(hub):
    client = _raw(hub)
    hub.create_tracked_consumer_group(STREAM, GROUP)
    hub.create_tracked_consumer_group(STREAM, "other")
    listener = client.pubsub()
    listener.psubscribe("*")
    listener.get_message(timeout=1)

    sent = _send_test(hub)

    assert client.xlen(STREAM) == 0 and client.xlen("events:all") == 0
    assert listener.get_message(timeout=0.2) is None          # nothing for SSE
    listener.close()
    assert event_delivery.read_group(hub, STREAM, "other", "c", count=10, scope=ADMIN,
                                     subscription=SUB)["events"] == []
    # The filters and the reader's Workspaces do not matter: it is addressed to them.
    picky = SimpleNamespace(event_types=["nothing"], filters={"subject_identifier": "nope"})
    [event] = _read(hub, ReaderScope(user_id=ALICE), sub=picky)["events"]
    assert event["entry_id"] == sent and sent.startswith("test:")
    assert event["metadata"]["test"] is True and event["delivery_count"] == 1
    assert _read(hub)["events"] == []


def test_test_event_is_redelivered_then_acknowledged(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    sent = _send_test(hub)
    real = _publish(hub)
    assert _ids(_read(hub)) == [sent, real]
    _wait()
    again = _read(hub, consumer="c2")
    assert {e["entry_id"]: (e["delivery_count"], e["redelivered"]) for e in again["events"]} == {
        sent: (2, True), real: (2, True)}
    assert event_delivery.ack(hub, STREAM, GROUP, [sent, real]) == 2
    assert event_delivery.ack(hub, STREAM, GROUP, [sent]) == 0
    _wait()
    assert _read(hub)["events"] == [] and _pending(hub) == []


def test_test_event_nobody_acknowledges_is_discarded(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    _send_test(hub)
    assert len(_read(hub, limit=2)["events"]) == 1
    _wait()
    assert _read(hub, limit=2)["events"][0]["delivery_count"] == 2
    _wait()
    last = _read(hub, limit=2)
    assert last["events"] == [] and last["dead_lettered"] == 0
    assert _raw(hub).xlen(hub.dead_letter_key(STREAM, GROUP)) == 0
    assert not hub.has_test_events(STREAM, GROUP)


def test_test_events_respect_count_expire_and_go_with_the_group(hub):
    hub.create_tracked_consumer_group(STREAM, GROUP)
    sent = [_send_test(hub) for _ in range(3)]
    real = _publish(hub)
    assert _ids(_read(hub, count=2)) == sent[:2]
    assert _ids(_read(hub, count=2)) == [sent[2], real]
    key = hub.test_event_key(STREAM, GROUP)
    assert 0 < _raw(hub).ttl(key) <= 86_400
    hub.delete_group_state(STREAM, GROUP)
    assert not _raw(hub).exists(key)


def test_trial_reads_the_window_across_pages(hub, monkeypatch):
    from core import event_test_delivery

    monkeypatch.setattr(event_test_delivery, "_PAGE", 3)
    entries = [_publish(hub, workspace="acme" if n % 2 else "other") for n in range(10)]
    member = ReaderScope(user_id=BOB, workspaces=frozenset({"acme"}))
    result = event_test_delivery.try_filter(
        hub, [STREAM], ["serving.deployment.failed"], {}, scope=member, hours=1, limit=2)
    assert (result["considered"], result["matched"]) == (5, 5)
    assert [e["entry_id"] for e in result["events"]] == [entries[9], entries[7]]
