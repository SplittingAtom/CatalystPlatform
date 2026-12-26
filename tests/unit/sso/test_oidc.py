"""Discovery, authorize URL, code exchange and ID token validation (CAT-299 AC)."""

import time
from urllib.parse import parse_qs, urlsplit

import pytest

from core.sso.discovery import validate_metadata
from core.sso.errors import SsoFlowError
from core.sso.oidc import authorization_url, exchange_code, validate_id_token

from .helpers import (
    CLIENT_ID, CLIENT_SECRET, ISSUER, OTHER_KEY, OTHER_TENANT, MockEntra, base_claims, discovery_doc,
    make_provider, mint, unsigned_token,
)

pytestmark = pytest.mark.asyncio
NONCE = "nonce-1"


async def _validate(entra: MockEntra, token: str, provider=None, nonce: str = NONCE):
    cache = entra.cache()
    metadata = await cache.discover(ISSUER, False)
    return await validate_id_token(cache, metadata, provider or make_provider(), token,
                                   issuer=ISSUER, expected_nonce=nonce)


async def _refused(token: str, reason: str = "token_invalid", **kwargs):
    with pytest.raises(SsoFlowError) as exc:
        await _validate(MockEntra(), token, **kwargs)
    assert exc.value.reason == reason


async def test_valid_token_accepted():
    claims = await _validate(MockEntra(), mint(base_claims()))
    assert claims["oid"] == "oid-alice"


async def test_wrong_nonce_refused():
    await _refused(mint(base_claims(nonce="other")))


async def test_wrong_audience_refused():
    await _refused(mint(base_claims(aud="someone-else")))


async def test_multiple_audiences_without_azp_refused():
    await _refused(mint(base_claims(aud=[CLIENT_ID, "other"])))


async def test_wrong_issuer_refused():
    await _refused(mint(base_claims(iss=f"https://login.microsoftonline.com/{OTHER_TENANT}/v2.0")),
                   "tenant_mismatch")


async def test_wrong_tid_refused():
    await _refused(mint(base_claims(tid=OTHER_TENANT)), "tenant_mismatch")


async def test_missing_tid_refused():
    await _refused(mint(base_claims(tid=None)), "tenant_mismatch")


async def test_expired_token_refused():
    now = int(time.time())
    await _refused(mint(base_claims(exp=now - 120, iat=now - 4000, nbf=now - 4000, auth_time=None)))


async def test_not_yet_valid_refused():
    await _refused(mint(base_claims(nbf=int(time.time()) + 600)))


async def test_old_auth_time_accepted():
    """Entra's auth_time is the last credential entry (can be days old): recorded, not refused."""
    claims = await _validate(MockEntra(), mint(base_claims(auth_time=int(time.time()) - 5 * 86400)))
    assert claims["auth_time"] < time.time() - 86400


async def test_future_auth_time_refused():
    await _refused(mint(base_claims(auth_time=int(time.time()) + 3600)))


async def test_missing_oid_refused():
    await _refused(mint(base_claims(oid=None)))


async def test_alg_none_refused():
    await _refused(unsigned_token(base_claims()))


async def test_hs256_keyed_with_client_secret_refused():
    import jwt

    token = jwt.encode(base_claims(), CLIENT_SECRET + "x" * 32, algorithm="HS256", headers={"kid": "test-kid-1"})
    await _refused(token)


async def test_foreign_signing_key_refused():
    await _refused(mint(base_claims(), key=OTHER_KEY))


async def test_unknown_kid_refused():
    await _refused(mint(base_claims(), kid="unknown-kid"))


async def test_discovery_issuer_mismatch_refused():
    with pytest.raises(ValueError, match="issuer_mismatch"):
        validate_metadata(discovery_doc(issuer="https://evil.example/v2.0"), ISSUER, False)


async def test_discovery_http_endpoints_refused_unless_test_mode():
    doc = {**discovery_doc(), "token_endpoint": "http://login.microsoftonline.com/t/token"}
    with pytest.raises(ValueError, match="token_endpoint_insecure"):
        validate_metadata(doc, ISSUER, False)
    assert validate_metadata(doc, ISSUER, True).token_endpoint.startswith("http://")


async def test_authorize_url_parameters():
    entra = MockEntra()
    metadata = await entra.cache().discover(ISSUER, False)
    url = authorization_url(metadata, make_provider(), redirect_uri="https://api/cb", state="st",
                            nonce="nn", code_challenge="cc")
    query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert query["response_type"] == "code" and query["scope"] == "openid profile email"
    assert query["prompt"] == "select_account" and query["code_challenge_method"] == "S256"
    assert query["state"] == "st" and query["nonce"] == "nn" and query["client_id"] == CLIENT_ID
    assert "claims" not in query


async def test_authorize_url_requests_acrs_when_mfa_required():
    metadata = await MockEntra().cache().discover(ISSUER, False)
    url = authorization_url(metadata, make_provider(require_mfa=True, acrs_value="c1"),
                            redirect_uri="https://api/cb", state="s", nonce="n", code_challenge="c")
    claims = parse_qs(urlsplit(url).query)["claims"][0]
    assert claims == '{"id_token":{"acrs":{"essential":true,"value":"c1"}}}'


async def test_exchange_posts_client_secret_and_verifier():
    entra = MockEntra()
    entra.id_token = "the-id-token"
    cache = entra.cache()
    metadata = await cache.discover(ISSUER, False)
    token = await exchange_code(cache, metadata, make_provider(), client_secret=CLIENT_SECRET,
                                code="the-code", verifier="the-verifier", redirect_uri="https://api/cb")
    assert token == "the-id-token"
    form = parse_qs(entra.requests[-1].content.decode())
    assert form["client_secret"] == [CLIENT_SECRET] and form["code_verifier"] == ["the-verifier"]
    assert form["grant_type"] == ["authorization_code"]


async def test_exchange_error_is_token_invalid():
    entra = MockEntra()
    entra.token_status = 400
    cache = entra.cache()
    metadata = await cache.discover(ISSUER, False)
    with pytest.raises(SsoFlowError) as exc:
        await exchange_code(cache, metadata, make_provider(), client_secret="x", code="c", verifier="v",
                            redirect_uri="r")
    assert exc.value.reason == "token_invalid"
