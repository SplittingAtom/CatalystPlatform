"""CAT-198: identity events on the Event Hub (core/auth_events.py).

Covers the AuditEventType -> event mapping, after-commit staging (nothing is
published for a rolled-back transaction), fire-and-forget publishing with a
failure metric, the events:auth allowlist, and that routes no longer publish
auth events directly.
"""

import ast
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

import core.auth_events as auth_events
from core import event_types
from core.metrics import AUTH_EVENTS_PUBLISH_FAILURES
from models.auth import AuditEventType

ACTOR = uuid4()
TARGET = uuid4()
REPO_ROOT = Path(__file__).resolve().parents[2]


def _types(events):
    return [e.event_type for e in events]


def _map(event_type, details=None, **kw):
    return auth_events.map_audit_event(event_type, actor_id=kw.get("actor_id", ACTOR),
                                       service_account_id=kw.get("service_account_id"),
                                       details=details or {})


class TestMapping:
    def test_user_created(self):
        [e] = _map(AuditEventType.USER_CREATED,
                   {"created_user_id": str(TARGET), "created_user_email": "ada@x.test"})
        assert e.event_type == event_types.USER_CREATED
        assert e.subject_type == "user" and e.subject_id == str(TARGET)
        assert e.data == {"target_user_id": str(TARGET), "target_email": "ada@x.test"}
        assert e.actor_id == str(ACTOR)

    def test_system_actor_when_no_actor(self):
        [e] = _map(AuditEventType.USER_CREATED, {"created_user_id": str(TARGET)}, actor_id=None)
        assert e.actor_id == "system"

    def test_hard_delete_is_deleted(self):
        [e] = _map(AuditEventType.USER_DELETED, {"deleted_user_id": str(TARGET), "hard": True})
        assert e.event_type == event_types.USER_DELETED

    def test_soft_delete_is_deactivated(self):
        [e] = _map(AuditEventType.USER_DELETED, {"deleted_user_id": str(TARGET), "hard": False})
        assert e.event_type == event_types.USER_DEACTIVATED
        assert e.subject_id == str(TARGET)

    @pytest.mark.parametrize("before,after,expected", [
        (True, False, [event_types.USER_DEACTIVATED]),
        (False, True, [event_types.USER_REACTIVATED]),
        (True, True, []),
    ])
    def test_user_updated_active_transitions(self, before, after, expected):
        details = {"updated_user_id": str(TARGET),
                   "changes": {"is_active": {"from": before, "to": after}}}
        assert _types(_map(AuditEventType.USER_UPDATED, details)) == expected

    @pytest.mark.parametrize("field", ["role_id", "is_super_admin", "group_ids"])
    def test_user_updated_permission_relevant_fields(self, field):
        details = {"updated_user_id": str(TARGET), "changes": {field: {"from": None, "to": "x"}}}
        [e] = _map(AuditEventType.USER_UPDATED, details)
        assert e.event_type == event_types.PERMISSION_CHANGED
        assert e.subject_type == "user" and e.data["reason"] == field

    def test_user_updated_cosmetic_change_publishes_nothing(self):
        details = {"updated_user_id": str(TARGET), "changes": {"display_name": {"from": "a", "to": "b"}}}
        assert _map(AuditEventType.USER_UPDATED, details) == ()

    def test_deactivation_and_role_change_in_one_update(self):
        details = {"updated_user_id": str(TARGET), "changes": {
            "is_active": {"from": True, "to": False}, "role_id": {"from": "r1", "to": "r2"}}}
        assert sorted(_types(_map(AuditEventType.USER_UPDATED, details))) == sorted(
            [event_types.USER_DEACTIVATED, event_types.PERMISSION_CHANGED])

    def test_role_permissions_changed(self):
        [e] = _map(AuditEventType.ROLE_UPDATED, {"role_id": "r1", "permissions_changed": True})
        assert (e.event_type, e.subject_type, e.subject_id) == (event_types.PERMISSION_CHANGED, "role", "r1")

    def test_role_rename_only_publishes_nothing(self):
        assert _map(AuditEventType.ROLE_UPDATED, {"role_id": "r1", "permissions_changed": False}) == ()

    @pytest.mark.parametrize("audit", [AuditEventType.ROLE_DELETED, AuditEventType.GROUP_DELETED])
    def test_role_or_group_deleted_changes_permissions(self, audit):
        key = "role_id" if audit is AuditEventType.ROLE_DELETED else "group_id"
        [e] = _map(audit, {key: "x1"})
        assert e.event_type == event_types.PERMISSION_CHANGED and e.data["reason"] == "deleted"

    def test_group_role_assigned_and_removed(self):
        [a] = _map(AuditEventType.GROUP_ROLE_ASSIGNED,
                   {"group_id": "g1", "old_role_id": None, "new_role_id": "r1"})
        [r] = _map(AuditEventType.GROUP_ROLE_REMOVED, {"group_id": "g1", "old_role_id": "r1"})
        assert a.event_type == event_types.GROUP_ROLE_ASSIGNED and a.data["new_role_id"] == "r1"
        assert r.event_type == event_types.GROUP_ROLE_REMOVED and r.subject_id == "g1"

    def test_group_role_change_with_member_change_emits_both(self):
        details = {"group_id": "g1", "new_role_id": "r1", "members_changed": True}
        assert sorted(_types(_map(AuditEventType.GROUP_ROLE_ASSIGNED, details))) == sorted(
            [event_types.GROUP_ROLE_ASSIGNED, event_types.PERMISSION_CHANGED])

    @pytest.mark.parametrize("flag", ["permissions_changed", "members_changed"])
    def test_group_updated_permission_relevant(self, flag):
        [e] = _map(AuditEventType.GROUP_UPDATED, {"group_id": "g1", flag: True})
        assert e.event_type == event_types.PERMISSION_CHANGED and e.subject_type == "group"

    def test_explicit_permission_changed(self):
        [e] = _map(AuditEventType.PERMISSION_CHANGED, {"role_id": "r1"})
        assert e.event_type == event_types.PERMISSION_CHANGED

    def test_service_key_revoked_and_rotated(self):
        sa = uuid4()
        [rev] = _map(AuditEventType.API_KEY_REVOKED, {"account_name": "etl"}, service_account_id=sa)
        [rot] = _map(AuditEventType.API_KEY_ROTATED, {}, service_account_id=sa)
        assert rev.event_type == event_types.APIKEY_REVOKED
        assert (rev.subject_type, rev.subject_id) == ("service_account", str(sa))
        assert rot.event_type == event_types.APIKEY_ROTATED

    @pytest.mark.parametrize("audit,reason", [
        (AuditEventType.PERSONAL_KEY_REVOKED, "revoked"),
        (AuditEventType.PERSONAL_KEYS_REVOKED_PASSWORD_CHANGE, "password_change"),
    ])
    def test_personal_key_revoked(self, audit, reason):
        [e] = _map(audit, {"key_id": "k1", "key_name": "laptop"}, actor_id=TARGET)
        assert e.event_type == event_types.PERSONAL_KEY_REVOKED
        assert e.subject_id == "k1" and e.data["reason"] == reason
        assert e.data["owner_user_id"] == str(TARGET)

    def test_syncs(self):
        [u] = _map(AuditEventType.USER_GROUP_SYNC, {"target_user_id": str(TARGET)})
        [g] = _map(AuditEventType.GROUP_SYNC_FROM_IDP, {"group_id": "g1"})
        assert u.event_type == event_types.USER_GROUPS_SYNCED
        assert g.event_type == event_types.GROUP_SYNCED

    def test_login_success_keeps_existing_user_login_shape(self):
        [e] = _map(AuditEventType.LOGIN_SUCCESS, {"email": "ada@x.test"}, actor_id=TARGET)
        assert e.event_type == event_types.USER_LOGIN
        assert e.actor_id == str(TARGET) and e.actor_name == "ada@x.test"

    def test_admin_password_reset(self):
        [e] = _map(AuditEventType.PASSWORD_CHANGE,
                   {"target_user_id": str(TARGET), "target_email": "ada@x.test", "reset_by_admin": True})
        assert e.event_type == event_types.USER_PASSWORD_RESET
        assert e.data == {"target_user_id": str(TARGET), "target_email": "ada@x.test"}

    @pytest.mark.parametrize("audit", [
        AuditEventType.LOGIN_FAILURE, AuditEventType.PERMISSION_DENIED, AuditEventType.ROLE_CREATED,
        AuditEventType.GROUP_CREATED, AuditEventType.API_KEY_CREATED, AuditEventType.LOGOUT,
    ])
    def test_unmapped_types_publish_nothing(self, audit):
        assert _map(audit, {}) == ()

    def test_malformed_details_never_raise(self):
        assert _map(AuditEventType.USER_UPDATED, {"changes": "not-a-dict"}) == ()
        assert _map(AuditEventType.USER_DELETED, None) == ()

    def test_no_ip_or_user_agent_in_any_payload(self):
        details = {"created_user_id": str(TARGET), "ip_address": "1.2.3.4", "user_agent": "x"}
        for e in _map(AuditEventType.USER_CREATED, details):
            assert "ip_address" not in e.data and "user_agent" not in e.data

    def test_every_mapped_type_is_allowlisted_on_events_auth(self):
        allowed = event_types.EVENT_TYPES_BY_STREAM["events:auth"]
        assert set(auth_events.PUBLISHED_EVENT_TYPES) <= allowed


@pytest.fixture
def published(monkeypatch):
    sent = []
    monkeypatch.setattr(auth_events, "_hub_available", lambda: True)
    monkeypatch.setattr(auth_events, "publish_auth_event",
                        lambda **kw: sent.append(kw) or True)
    return sent


class TestAfterCommitStaging:
    def _record(self):
        auth_events.record_audit_event(AuditEventType.USER_CREATED, actor_id=ACTOR,
                                       details={"created_user_id": str(TARGET)})

    def test_outside_a_transaction_publishes_immediately(self, published):
        self._record()
        assert len(published) == 1

    def test_staged_until_the_transaction_commits(self, published):
        with auth_events.after_commit():
            self._record()
            assert published == []
        assert len(published) == 1

    def test_rolled_back_transaction_publishes_nothing(self, published):
        with pytest.raises(RuntimeError):
            with auth_events.after_commit():
                self._record()
                raise RuntimeError("rollback")
        assert published == []
        # The scope is cleaned up: the next record publishes immediately.
        self._record()
        assert len(published) == 1

    def test_nested_scopes_flush_independently(self, published):
        with auth_events.after_commit():
            with auth_events.after_commit():
                self._record()
            assert len(published) == 1  # inner transaction committed
            self._record()
            assert len(published) == 1
        assert len(published) == 2


class TestFireAndForget:
    def _failures(self, event_type):
        return AUTH_EVENTS_PUBLISH_FAILURES.labels(event_type=event_type)._value.get()

    def _event(self):
        return auth_events.map_audit_event(AuditEventType.USER_CREATED, actor_id=ACTOR,
                                           service_account_id=None,
                                           details={"created_user_id": str(TARGET)})[0]

    def test_publisher_exception_is_swallowed_logged_and_counted(self, monkeypatch, caplog):
        monkeypatch.setattr(auth_events, "_hub_available", lambda: True)

        def boom(**kw):
            raise RuntimeError("valkey down")

        monkeypatch.setattr(auth_events, "publish_auth_event", boom)
        before = self._failures(event_types.USER_CREATED)
        auth_events.publish(self._event())  # must not raise
        assert self._failures(event_types.USER_CREATED) == before + 1
        assert "Identity event publish failed" in caplog.text

    def test_publisher_reporting_failure_is_counted(self, monkeypatch):
        monkeypatch.setattr(auth_events, "_hub_available", lambda: True)
        monkeypatch.setattr(auth_events, "publish_auth_event", lambda **kw: False)
        before = self._failures(event_types.USER_CREATED)
        auth_events.publish(self._event())
        assert self._failures(event_types.USER_CREATED) == before + 1

    def test_disabled_event_hub_is_a_no_op_not_a_failure(self, monkeypatch):
        monkeypatch.setattr(auth_events, "_hub_available", lambda: False)
        monkeypatch.setattr(auth_events, "publish_auth_event",
                            lambda **kw: pytest.fail("must not publish"))
        before = self._failures(event_types.USER_CREATED)
        auth_events.publish(self._event())
        assert self._failures(event_types.USER_CREATED) == before

    def test_mapping_errors_never_fail_the_write(self, monkeypatch):
        def broken(*a, **kw):
            raise KeyError("bug")

        monkeypatch.setattr(auth_events, "map_audit_event", broken)
        auth_events.record_audit_event(AuditEventType.USER_CREATED, actor_id=ACTOR, details={})


class TestEnvelope:
    def test_publish_auth_event_builds_the_identity_envelope(self, monkeypatch):
        import core.event_publishers as pubs

        captured = {}
        monkeypatch.setattr(pubs, "_safe_publish",
                            lambda stream, event: captured.update(stream=stream, event=event) or "1-0")
        ok = pubs.publish_auth_event(
            event_type=event_types.PERMISSION_CHANGED, user_id=str(ACTOR), user_email="",
            subject_type="role", subject_identifier="r1", data={"reason": "permissions"},
        )
        assert ok is True
        event = captured["event"]
        assert captured["stream"] == "events:auth"
        assert (event.subject.type, event.subject.identifier) == ("role", "r1")
        assert event.data == {"reason": "permissions"}
        assert event.actor.id == str(ACTOR)

    def test_legacy_call_shape_still_works(self, monkeypatch):
        import core.event_publishers as pubs

        captured = {}
        monkeypatch.setattr(pubs, "_safe_publish",
                            lambda stream, event: captured.update(event=event) or None)
        assert pubs.publish_auth_event("user.login", user_id="u", user_email="a@x.test") is False
        assert captured["event"].subject.identifier == "a@x.test"


class TestRoutesDoNotPublishDirectly:
    def test_no_publish_auth_event_in_api_routes(self):
        offenders = []
        for path in (REPO_ROOT / "api/routes").rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.ImportFrom) and any(
                        a.name == "publish_auth_event" for a in node.names):
                    offenders.append(str(path.relative_to(REPO_ROOT)))
        assert offenders == []


class TestIdentityStreamIsServerOnly:
    def test_events_auth_rest_publishing_needs_admin(self):
        """A user_management contributor must not be able to forge identity events."""
        from core.event_stream_access import STREAM_PUBLISH_ACCESS, STREAM_READ_ACCESS
        from models.auth import AccessLevel

        assert STREAM_PUBLISH_ACCESS["events:auth"] == ("user_management", AccessLevel.ADMIN)
        assert "events:auth" in STREAM_READ_ACCESS  # still subscribable
