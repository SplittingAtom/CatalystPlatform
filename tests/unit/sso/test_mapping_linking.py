"""Mapping engine (§7 rules), ceiling, C11 seed and local-proof linking (CAT-300/301)."""

from dataclasses import replace

from core.sso.linking import can_unlink, link_by_local_proof
from core.sso.mapping import apply_idp_access, is_group_mappable, seed_default_mappings
from core.sso.repository import PLATFORM_ADMINISTRATORS_GROUP_ID

from .helpers import PROVIDER_ID, FakeStore, make_provider, make_user

G_DE = "b0000001-0000-0000-0000-000000000002"
G_BA = "b0000001-0000-0000-0000-000000000003"
G_UM = "c0000000-0000-4000-8000-000000000009"  # grants user_management contributor
MANAGED = f"idp:{PROVIDER_ID}"


def _store():
    store = FakeStore(make_provider())
    store.mappings += [(PROVIDER_ID, "Catalyst.DataEngineer", G_DE), (PROVIDER_ID, "Catalyst.BA", G_BA),
                       (PROVIDER_ID, "Catalyst.Admin", PLATFORM_ADMINISTRATORS_GROUP_ID),
                       (PROVIDER_ID, "Catalyst.UM", G_UM)]
    store.escalating.add(G_UM)
    return store


def test_desired_inserted_and_audited():
    store, user = _store(), make_user()
    change = apply_idp_access(store, user_id=user.id, provider_id=PROVIDER_ID, values=["Catalyst.DataEngineer"])
    assert change.added == {G_DE} and store.memberships == {(user.id, G_DE): MANAGED}
    assert store.audits[-1][0] == "sso_membership_changed"
    assert store.audits[-1][1]["added"] == [G_DE]


def test_managed_rows_removed_when_undesired():
    store, user = _store(), make_user()
    store.memberships[(user.id, G_BA)] = MANAGED
    change = apply_idp_access(store, user_id=user.id, provider_id=PROVIDER_ID, values=["Catalyst.DataEngineer"])
    assert change.removed == {G_BA} and (user.id, G_BA) not in store.memberships


def test_manual_membership_untouched():
    store, user = _store(), make_user()
    store.memberships[(user.id, G_BA)] = None   # manual, not desired: stays
    store.memberships[(user.id, G_DE)] = None   # manual, desired: stays manual
    change = apply_idp_access(store, user_id=user.id, provider_id=PROVIDER_ID, values=["Catalyst.DataEngineer"])
    assert not change.changed
    assert store.memberships == {(user.id, G_BA): None, (user.id, G_DE): None}


def test_other_providers_rows_untouched():
    store, user = _store(), make_user()
    store.memberships[(user.id, G_BA)] = "idp:00000000-0000-4000-8000-0000000000aa"
    apply_idp_access(store, user_id=user.id, provider_id=PROVIDER_ID, values=[])
    assert (user.id, G_BA) in store.memberships


def test_ceiling_skips_platform_admins_and_user_management_groups_at_apply():
    store, user = _store(), make_user()
    change = apply_idp_access(store, user_id=user.id, provider_id=PROVIDER_ID,
                              values=["Catalyst.Admin", "Catalyst.UM"])
    assert not store.memberships and change.refused == {PLATFORM_ADMINISTRATORS_GROUP_ID, G_UM}


def test_ceiling_refuses_mapping_targets():
    store = _store()
    assert not is_group_mappable(store, PLATFORM_ADMINISTRATORS_GROUP_ID)
    assert not is_group_mappable(store, G_UM)
    assert is_group_mappable(store, G_DE)


def test_c11_seed_maps_role_groups_and_skips_missing_and_platform_admins():
    store = FakeStore(make_provider())
    store.groups_by_name = {"Data Engineers": G_DE, "Viewers": "b0000001-0000-0000-0000-000000000005",
                            "Platform Administrators": PLATFORM_ADMINISTRATORS_GROUP_ID}
    rows = seed_default_mappings(store, PROVIDER_ID, None)
    assert {r["claim_value"] for r in rows} == {"Catalyst.DataEngineer", "Catalyst.Viewer"}
    assert all(g != PLATFORM_ADMINISTRATORS_GROUP_ID for _, _, g in store.mappings)


# -- linking ----------------------------------------------------------------------
def _payload(user, **overrides):
    payload = {"provider_id": PROVIDER_ID, "subject": "oid-alice", "tenant_id": "t",
               "email": user.email, "target_user_id": user.id}
    payload.update(overrides)
    return payload


def test_local_proof_links_target_user():
    store, user = FakeStore(make_provider()), make_user()
    assert link_by_local_proof(store, _payload(user), user)
    assert store.identities[(PROVIDER_ID, "oid-alice")]["linked_via"] == "local_proof"


def test_local_proof_other_user_discarded():
    store, user, other = FakeStore(make_provider()), make_user(), make_user(email="bob@contoso.com")
    assert not link_by_local_proof(store, _payload(user), other)
    assert not store.identities


def test_local_proof_refused_for_setup_super_admin_and_disabled_provider():
    store = FakeStore(make_provider())
    admin = make_user(setup_super_admin=True, is_super_admin=True)
    assert not link_by_local_proof(store, _payload(admin), admin)
    store.providers[PROVIDER_ID] = make_provider(enabled=False)
    user = make_user()
    assert not link_by_local_proof(store, _payload(user), user)


def test_local_proof_refused_when_address_changed():
    store, user = FakeStore(make_provider()), make_user()
    assert not link_by_local_proof(store, _payload(user, email="eve@contoso.com"), user)


def test_cannot_unlink_only_sign_in_method():
    sso_only = make_user(is_idp_managed=True)
    assert not can_unlink(sso_only, 1)
    assert can_unlink(sso_only, 2)
    assert can_unlink(replace(sso_only, is_idp_managed=False), 1)
