"""Sign-in orchestration rules (CAT-299/300/301 AC) against an in-memory store."""

from dataclasses import replace

import pytest

from core.sso.claims import identity_from_claims
from core.sso.errors import SsoFlowError
from core.sso.sign_in import SignInFlow

from .helpers import PROVIDER_ID, FakeBridge, FakeStore, base_claims, make_provider, make_user

pytestmark = pytest.mark.asyncio

GROUP_DE = "b0000001-0000-0000-0000-000000000002"


async def _inline(fn, *args, **kwargs):
    return fn(*args, **kwargs)


def _setup(provider=None, mapped=True):
    provider = provider or make_provider()
    store, bridge = FakeStore(provider), FakeBridge()
    if mapped:
        store.mappings.append((provider.id, "Catalyst.DataEngineer", GROUP_DE))
    flow = SignInFlow(store, bridge, run=_inline, decode_access_token=FakeBridge.decode)
    return provider, store, bridge, flow


def _identity(provider, **claims):
    return identity_from_claims(base_claims(**claims), provider)


async def _refused(flow, provider, identity, reason):
    with pytest.raises(SsoFlowError) as exc:
        await flow.complete(provider, identity)
    assert exc.value.reason == reason


async def test_jit_creates_sso_only_user_with_mapped_group_and_session():
    provider, store, bridge, flow = _setup()
    outcome = await flow.complete(provider, _identity(provider))
    assert outcome.kind == "session" and outcome.session["access_token"]
    user = store.users[outcome.user_id]
    assert user.is_idp_managed and not user.is_super_admin and user.role_id is None
    assert store.memberships == {(user.id, GROUP_DE): f"idp:{PROVIDER_ID}"}
    assert store.identities[(provider.id, "oid-alice")]["linked_via"] == "jit"
    [session] = store.sessions.values()
    assert session.expires_at is not None  # max_session_hours default 12
    assert bridge.created == ["alice@contoso.com"]


async def test_first_user_rule_never_applied_on_empty_db():
    provider, store, _, flow = _setup()
    assert not store.users
    outcome = await flow.complete(provider, _identity(provider))
    assert store.users[outcome.user_id].is_super_admin is False


async def test_unmapped_identity_gets_no_user():
    provider, store, bridge, flow = _setup(mapped=False)
    await _refused(flow, provider, _identity(provider), "no_access")
    assert not store.users and not bridge.created


async def test_unverified_address_gets_no_jit_user():
    provider, store, _, flow = _setup()
    await _refused(flow, provider, _identity(provider, upn="eve@fabrikam.com"), "no_access")
    assert not store.users


async def test_jit_disabled_gets_no_user():
    provider, store, _, flow = _setup(make_provider(jit_provisioning=False))
    await _refused(flow, provider, _identity(provider), "no_access")


async def test_jit_refused_when_orphan_gotrue_identity_exists():
    provider, store, bridge, flow = _setup()
    store.gotrue_users["alice@contoso.com"] = {"id": "g1", "has_password": False, "app_user_id": None}
    await _refused(flow, provider, _identity(provider), "gotrue_identity_exists")
    assert not store.users


def _expected_link_user(store, provider, **gotrue):
    user = store.add_user(make_user(supabase_id=None), password=False)
    store.expected.add((provider.id, user.id))
    if gotrue:
        store.gotrue_users[user.email] = {"id": "g-existing", **gotrue}
    return user


async def test_adopting_gotrue_user_refused_when_it_has_a_password():
    provider, store, bridge, flow = _setup()
    _expected_link_user(store, provider, has_password=True, app_user_id=None)
    bridge.add("alice@contoso.com", "g-existing")
    await _refused(flow, provider, _identity(provider, xms_edov=True, email="alice@contoso.com"),
                   "gotrue_identity_exists")
    assert not bridge.sessions_for


async def test_adopting_gotrue_user_refused_when_bound_to_another_app_user():
    provider, store, bridge, flow = _setup()
    _expected_link_user(store, provider, has_password=False, app_user_id="someone-else")
    bridge.add("alice@contoso.com", "g-existing")
    await _refused(flow, provider, _identity(provider, xms_edov=True, email="alice@contoso.com"),
                   "gotrue_identity_exists")


async def test_adopting_passwordless_unbound_gotrue_user_allowed():
    provider, store, bridge, flow = _setup()
    user = _expected_link_user(store, provider, has_password=False, app_user_id=None)
    bridge.add("alice@contoso.com", "g-existing")
    outcome = await flow.complete(provider, _identity(provider, xms_edov=True, email="alice@contoso.com"))
    assert outcome.kind == "session" and store.users[user.id].supabase_id == "g-existing"


async def test_unverified_address_never_offers_link():
    provider, store, _, flow = _setup()
    store.add_user(make_user(email="eve@fabrikam.com"))
    await _refused(flow, provider, _identity(provider, upn="eve@fabrikam.com"), "link_not_possible")


async def test_existing_email_never_auto_links():
    provider, store, bridge, flow = _setup()
    user = store.add_user(make_user())
    outcome = await flow.complete(provider, _identity(provider, xms_edov=True, email="alice@contoso.com"))
    assert outcome.kind == "link_required"
    assert outcome.link_payload["target_user_id"] == user.id
    assert not store.identities and not bridge.sessions_for


async def test_existing_user_without_password_not_linkable():
    provider, store, _, flow = _setup()
    store.add_user(make_user(), password=False)
    await _refused(flow, provider, _identity(provider), "link_unavailable")


async def _refusal(flow, provider, identity):
    with pytest.raises(SsoFlowError) as exc:
        await flow.complete(provider, identity)
    return exc.value


async def test_expected_link_without_xms_edov_names_the_missing_claim():
    """The 2026-12-05 live case: admin expected the link, Entra sent no xms_edov."""
    provider, store, _, flow = _setup()
    _expected_link_user(store, provider)
    err = await _refusal(flow, provider, _identity(provider))
    assert (err.reason, err.code, err.detail) == ("link_unavailable", "link_unavailable",
                                                  "expected_link_not_eligible")
    assert err.diagnostics["expected_link_missing"] == ["xms_edov"]
    assert err.diagnostics["email_source"] == "upn" and err.diagnostics["email_verified"] is True
    assert (provider.id, next(iter(store.users))) in store.expected  # expectation not consumed


async def test_eligible_token_without_expectation_says_so():
    provider, store, _, flow = _setup()
    store.add_user(make_user(), password=False)
    err = await _refusal(flow, provider, _identity(provider, xms_edov=True, email="alice@contoso.com"))
    assert (err.reason, err.detail) == ("link_unavailable", "no_expected_link")


async def test_unverified_link_refusal_stays_generic_for_the_browser():
    provider, store, _, flow = _setup()
    store.add_user(make_user(email="eve@fabrikam.com"), password=False)
    err = await _refusal(flow, provider, _identity(provider, upn="eve@fabrikam.com"))
    assert (err.reason, err.code, err.detail) == ("link_not_possible", "not_allowed", "address_unverified")
    assert err.diagnostics["expected_link_missing"] == ["allowed_domain", "email_verified", "xms_edov"]


@pytest.mark.parametrize("kwargs,claims,detail", [
    ({"mapped": False}, {}, "no_mapped_value"),
    ({}, {"upn": "eve@fabrikam.com"}, "address_unverified"),
    ({"provider": "nojit"}, {}, "jit_disabled"),
])
async def test_jit_refusals_carry_precise_detail_and_values(kwargs, claims, detail):
    if kwargs.get("provider") == "nojit":
        kwargs = {"provider": make_provider(jit_provisioning=False)}
    provider, _, _, flow = _setup(**kwargs)
    err = await _refusal(flow, provider, _identity(provider, **claims))
    assert (err.reason, err.code, err.detail) == ("no_access", "not_allowed", detail)
    assert err.diagnostics["access_values"] == ["Catalyst.DataEngineer"]
    assert err.diagnostics["access_claim"] == "roles"


async def test_setup_super_admin_never_linked():
    provider, store, _, flow = _setup()
    user = store.add_user(make_user(is_super_admin=True, setup_super_admin=True))
    store.expected.add((provider.id, user.id))
    await _refused(flow, provider, _identity(provider, xms_edov=True, email="alice@contoso.com"),
                   "break_glass_account")
    assert not store.identities


async def test_expected_link_needs_xms_edov_and_verified_domain():
    provider, store, bridge, flow = _setup()
    user = store.add_user(make_user())
    bridge.add(user.email, user.supabase_id)
    store.expected.add((provider.id, user.id))
    outcome = await flow.complete(provider, _identity(provider))  # no xms_edov
    assert outcome.kind == "link_required" and (provider.id, user.id) in store.expected
    outcome = await flow.complete(provider, _identity(provider, xms_edov=True, email="alice@contoso.com"))
    assert outcome.kind == "session" and outcome.user_id == user.id
    assert store.identities[(provider.id, "oid-alice")]["linked_via"] == "admin_expected"
    assert (provider.id, user.id) not in store.expected  # single use


async def test_linked_identity_signs_in_and_deactivated_refused():
    provider, store, bridge, flow = _setup()
    user = store.add_user(make_user())
    bridge.add(user.email, user.supabase_id)
    store.identities[(provider.id, "oid-alice")] = {"user_id": user.id, "linked_via": "local_proof"}
    assert (await flow.complete(provider, _identity(provider))).kind == "session"
    store.users[user.id] = replace(user, is_active=False)
    await _refused(flow, provider, _identity(provider), "deactivated")


async def test_linked_user_loses_access_when_claims_match_nothing():
    provider, store, bridge, flow = _setup()
    user = store.add_user(make_user())
    bridge.add(user.email, user.supabase_id)
    store.identities[(provider.id, "oid-alice")] = {"user_id": user.id, "linked_via": "local_proof"}
    store.memberships[(user.id, GROUP_DE)] = f"idp:{provider.id}"
    await _refused(flow, provider, _identity(provider, roles=["Unmapped"]), "no_access")
    assert not store.memberships


async def test_mfa_required_and_unproven_refused_before_side_effects():
    provider, store, bridge, flow = _setup(make_provider(require_mfa=True))
    await _refused(flow, provider, _identity(provider, amr=["pwd"]), "mfa_missing")
    assert not store.users and not bridge.created
    outcome = await flow.complete(provider, _identity(provider, acrs=["c1"]))
    assert outcome.kind == "session"


async def test_groups_overage_refused():
    provider, store, _, flow = _setup(make_provider(access_claim="groups"))
    await _refused(flow, provider, _identity(provider, hasgroups=True), "groups_overage")


async def test_gotrue_email_updated_when_changed():
    provider, store, bridge, flow = _setup()
    user = store.add_user(make_user())
    bridge.add("old@contoso.com", user.supabase_id)
    store.identities[(provider.id, "oid-alice")] = {"user_id": user.id, "linked_via": "jit"}
    await flow.complete(provider, _identity(provider))
    assert bridge.users[user.supabase_id]["email"] == "alice@contoso.com"


async def test_session_without_cap_when_max_hours_null():
    provider, store, _, flow = _setup(make_provider(max_session_hours=None))
    await flow.complete(provider, _identity(provider))
    [session] = store.sessions.values()
    assert session.expires_at is None


async def test_default_runner_is_to_thread():
    provider, store, bridge, _ = _setup()
    flow = SignInFlow(store, bridge, decode_access_token=FakeBridge.decode)
    outcome = await flow.complete(provider, _identity(provider))
    assert outcome.kind == "session"
