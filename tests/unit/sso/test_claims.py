"""Address, overage, access values and MFA rules (spec §5.4, §7, §8)."""

from core.sso.claims import access_values, address_of, identity_from_claims, mfa_satisfied

from .helpers import base_claims, make_provider

PROVIDER = make_provider()


def test_email_used_only_with_xms_edov():
    claims = base_claims(email="Boss@Contoso.com", upn="alice@contoso.com")
    assert address_of(claims, PROVIDER) == ("alice@contoso.com", True)
    claims = base_claims(email="Boss@Contoso.com", xms_edov=True)
    assert address_of(claims, PROVIDER) == ("boss@contoso.com", True)


def test_upn_outside_allowed_domains_is_unverified():
    assert address_of(base_claims(upn="eve@fabrikam.com"), PROVIDER) == ("eve@fabrikam.com", False)


def test_preferred_username_fallback_is_never_verified():
    claims = base_claims(upn=None, preferred_username="alice@contoso.com")
    assert address_of(claims, PROVIDER) == ("alice@contoso.com", False)


def test_guest_upn_is_unverified():
    claims = base_claims(upn="bob_fabrikam.com#EXT#@contoso.com")
    assert address_of(claims, PROVIDER)[1] is False


def test_no_address():
    assert address_of(base_claims(upn=None, preferred_username=None), PROVIDER) == (None, False)


def test_roles_and_groups_values():
    assert access_values(base_claims(roles=["A", "A", 3, "B"]), "roles") == ("A", "B")
    assert access_values(base_claims(groups=["g1"]), "groups") == ("g1",)
    assert access_values(base_claims(roles=None), "roles") == ()


def test_groups_overage_detected():
    assert access_values(base_claims(_claim_names={"groups": "src1"}), "groups") is None
    assert access_values(base_claims(hasgroups=True), "groups") is None
    # app roles are unaffected by a groups overage
    assert access_values(base_claims(hasgroups=True), "roles") == ("Catalyst.DataEngineer",)


def test_mfa_via_acrs_or_amr():
    provider = make_provider(require_mfa=True)
    assert not mfa_satisfied(identity_from_claims(base_claims(amr=["pwd"]), provider), "c1")
    assert mfa_satisfied(identity_from_claims(base_claims(acrs=["c1"]), provider), "c1")
    assert mfa_satisfied(identity_from_claims(base_claims(acrs="c1"), provider), "c1")
    assert mfa_satisfied(identity_from_claims(base_claims(amr=["pwd", "mfa"]), provider), "c1")
    assert not mfa_satisfied(identity_from_claims(base_claims(acrs=["c2"]), provider), "c1")


def test_identity_keeps_ids_not_tokens():
    identity = identity_from_claims(base_claims(name="Al\nice"), PROVIDER)
    assert identity.subject == "oid-alice" and identity.name == "Al ice"


def test_email_source_reports_the_claim_used():
    from core.sso.claims import address_source

    assert address_source({"xms_edov": True, "email": "a@contoso.com", "upn": "b@contoso.com"}) == "email"
    assert address_source({"email": "a@contoso.com", "upn": "b@contoso.com"}) == "upn"
    assert address_source({"preferred_username": "c@contoso.com"}) == "preferred_username"
    assert address_source({}) == "none"
