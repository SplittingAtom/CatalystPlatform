"""Fetching and validating a client's metadata document under the outbound rules."""

import json
import socket

import httpx
import pytest

from core.oauth import client_metadata as cm
from core.oauth.client_metadata import MetadataError
from core.oauth.settings import Deployment

URL = "https://client.example.test/oauth/client.json"
PUBLIC_IP = "93.184.216.34"
DOC = {"client_id": URL, "client_name": "Example", "client_uri": "https://client.example.test",
       "redirect_uris": ["https://client.example.test/callback", "http://127.0.0.1/callback"],
       "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
       "token_endpoint_auth_method": "none"}


def deployment(**kwargs) -> Deployment:
    return Deployment(issuer="https://api.example.test", ui_base_url="https://ui.example.test",
                      allowed_hosts=kwargs.get("allowed_hosts", ()),
                      test_insecure_origins=kwargs.get("test_insecure_origins", ()))


def resolver(*addresses):
    calls = []

    def resolve(host, port, **kwargs):
        calls.append(host)
        return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port))
                for a in addresses]
    resolve.calls = calls
    return resolve


def serving(body=None, *, status=200, content_type="application/json", headers=None, seen=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        raw = json.dumps(DOC if body is None else body) if not isinstance(body, (bytes, str)) else body
        return httpx.Response(status, content=raw, headers={"content-type": content_type, **(headers or {})})
    return httpx.MockTransport(handler)


async def fetch(transport, *, url=URL, resolve=None, dep=None):
    return await cm.fetch_client_document(url, dep or deployment(), resolve=resolve or resolver(PUBLIC_IP),
                                          transport=transport)


async def test_valid_document_is_fetched_from_the_checked_address():
    seen, resolve = [], resolver(PUBLIC_IP)
    document = await fetch(serving(headers={"cache-control": "public, max-age=7200"}, seen=seen), resolve=resolve)
    assert document.client_id == URL and document.client_name == "Example"
    assert document.redirect_uris == tuple(DOC["redirect_uris"]) and document.cache_seconds == 7200
    assert document.document == {"client_name": "Example", "redirect_uris": DOC["redirect_uris"],
                                 "grant_types": ["authorization_code", "refresh_token"],
                                 "client_uri": "https://client.example.test"}
    request = seen[0]
    # One resolution; the connection goes to that address, TLS and Host use the name.
    assert resolve.calls == ["client.example.test"]
    assert str(request.url) == f"https://{PUBLIC_IP}/oauth/client.json"
    assert request.headers["host"] == "client.example.test"
    assert request.extensions["sni_hostname"] == "client.example.test"
    assert request.method == "GET" and "authorization" not in request.headers and "cookie" not in request.headers


@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.0.0.5", "192.168.1.80", "172.16.3.4", "169.254.169.254", "0.0.0.0", "::1",
    "fd00:ec2::254", "fe80::1", "100.64.0.1", "100.100.100.200", "198.18.0.1", "2001:db8::1",
    "::ffff:10.0.0.1", "224.0.0.1", "240.0.0.1",
])
async def test_document_on_a_private_or_special_address_is_refused(address):
    seen = []
    with pytest.raises(MetadataError) as err:
        await fetch(serving(seen=seen), resolve=resolver(address))
    assert err.value.code == "blocked_address" and seen == []  # no request was made


async def test_a_port_in_the_client_id_is_kept_and_sent_in_the_host_header():
    seen = []
    url = "https://client.example.test:8443/c.json"
    await fetch(serving({**DOC, "client_id": url}, seen=seen), url=url)
    assert str(seen[0].url) == f"https://{PUBLIC_IP}:8443/c.json"
    assert seen[0].headers["host"] == "client.example.test:8443"


async def test_ipv6_address_is_bracketed():
    seen = []
    await fetch(serving(seen=seen), resolve=resolver("2606:2800:220:1:248:1893:25c8:1946"))
    assert str(seen[0].url) == "https://[2606:2800:220:1:248:1893:25c8:1946]/oauth/client.json"


async def test_one_private_address_among_public_ones_is_enough_to_refuse():
    seen = []
    with pytest.raises(MetadataError) as err:
        await fetch(serving(seen=seen), resolve=resolver(PUBLIC_IP, "10.0.0.5"))
    assert err.value.code == "blocked_address" and seen == []


@pytest.mark.parametrize("url", [
    "https://localhost/client.json", "https://api.catalyst.svc/client.json",
    "https://thing.cluster.local/client.json", "https://metadata.google.internal/c",
    "https://10.0.0.5/client.json", "https://127.0.0.1/client.json", "https://[::1]/client.json",
    "https://169.254.169.254/latest/meta-data",
])
async def test_internal_names_and_literal_addresses_are_refused(url):
    seen = []
    with pytest.raises(MetadataError) as err:
        await fetch(serving(seen=seen), url=url)
    assert err.value.code == "blocked_address" and seen == []


@pytest.mark.parametrize("url", [
    "http://client.example.test/client.json", "https://client.example.test", "cmcp_client_x",
    "https://client.example.test/c?x=1", "https://u:p@client.example.test/c", "file:///etc/passwd",
])
async def test_addresses_that_are_not_document_client_ids_are_never_fetched(url):
    seen = []
    with pytest.raises(MetadataError) as err:
        await fetch(serving(seen=seen), url=url)
    assert err.value.code == "invalid_client_id" and seen == []


async def test_operator_allow_list_exempts_private_ranges_but_not_loopback_or_metadata():
    dep = deployment(allowed_hosts=("*.example.test",))
    assert (await fetch(serving(), resolve=resolver("192.168.1.80"), dep=dep)).client_name == "Example"
    for address in ("127.0.0.1", "169.254.169.254", "0.0.0.0"):
        with pytest.raises(MetadataError) as err:
            await fetch(serving(), resolve=resolver(address), dep=dep)
        assert err.value.code == "blocked_address"
    with pytest.raises(MetadataError):  # the pattern does not cover other names
        await fetch(serving(), url="https://client.other.test/c", resolve=resolver("192.168.1.80"), dep=dep)


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
async def test_redirects_are_never_followed(status):
    seen = []
    transport = serving(status=status, headers={"location": "https://10.0.0.5/internal"}, seen=seen)
    with pytest.raises(MetadataError) as err:
        await fetch(transport)
    assert err.value.code == "bad_status" and len(seen) == 1


@pytest.mark.parametrize("status", [204, 400, 401, 403, 404, 500, 503])
async def test_any_status_but_200_is_refused(status):
    with pytest.raises(MetadataError) as err:
        await fetch(serving(status=status))
    assert err.value.code == "bad_status"


async def test_size_limit():
    padded = {**DOC, "padding": "x" * cm.MAX_BYTES}
    with pytest.raises(MetadataError) as err:
        await fetch(serving(padded))
    assert err.value.code == "too_large"
    assert (await fetch(serving({**DOC, "padding": "x" * 3000}))).client_name == "Example"


@pytest.mark.parametrize("body,content_type", [
    ("<html>hi</html>", "text/html"), (json.dumps(DOC), "text/plain"), ("not json", "application/json"),
    (b"\xff\xfe", "application/json"),
])
async def test_non_json_is_refused(body, content_type):
    with pytest.raises(MetadataError) as err:
        await fetch(serving(body, content_type=content_type))
    assert err.value.code == "not_json"


async def test_json_with_a_more_specific_content_type_is_accepted():
    assert (await fetch(serving(content_type="application/client-metadata+json"))).client_name == "Example"


async def test_network_failure_and_dns_failure():
    def boom(request):
        raise httpx.ConnectTimeout("slow")

    with pytest.raises(MetadataError) as err:
        await fetch(httpx.MockTransport(boom))
    assert err.value.code == "unreachable"

    def no_dns(host, port, **kwargs):
        raise socket.gaierror("nope")

    with pytest.raises(MetadataError) as err:
        await fetch(serving(), resolve=no_dns)
    assert err.value.code == "unreachable"


@pytest.mark.parametrize("change,code", [
    ({"client_id": "https://client.example.test/oauth/other.json"}, "client_id_mismatch"),
    ({"client_id": URL + "/"}, "client_id_mismatch"),
    ({"client_id": URL.upper()}, "client_id_mismatch"),
    ({"client_id": None}, "client_id_mismatch"),
    ({"client_name": None}, "invalid_document"),
    ({"client_name": ""}, "invalid_document"),
    ({"client_name": "x" * 201}, "invalid_document"),
    ({"client_name": "Trusted\nApp"}, "invalid_document"),
    ({"client_name": ["a"]}, "invalid_document"),
    ({"redirect_uris": []}, "invalid_redirect_uris"),
    ({"redirect_uris": "https://client.example.test/callback"}, "invalid_redirect_uris"),
    ({"redirect_uris": ["http://client.example.test/callback"]}, "invalid_redirect_uris"),
    ({"redirect_uris": ["cursor://cb"]}, "invalid_redirect_uris"),
    ({"redirect_uris": ["https://client.example.test/cb#x"]}, "invalid_redirect_uris"),
    ({"redirect_uris": ["https://a.test/cb"] * 21}, "invalid_redirect_uris"),
    ({"redirect_uris": [5]}, "invalid_redirect_uris"),
    ({"token_endpoint_auth_method": "client_secret_basic"}, "unsupported_auth_method"),
    ({"token_endpoint_auth_method": "client_secret_post"}, "unsupported_auth_method"),
    ({"token_endpoint_auth_method": "client_secret_jwt"}, "unsupported_auth_method"),
    ({"token_endpoint_auth_method": "private_key_jwt"}, "unsupported_auth_method"),
    ({"client_secret": "s3cret"}, "invalid_document"),
    ({"client_secret_expires_at": 0}, "invalid_document"),
    ({"grant_types": ["client_credentials"]}, "invalid_document"),
    ({"response_types": ["token"]}, "invalid_document"),
])
async def test_invalid_documents(change, code):
    with pytest.raises(MetadataError) as err:
        await fetch(serving({**DOC, **change}))
    assert err.value.code == code


@pytest.mark.parametrize("body", [[], "string", 5, None])
async def test_document_must_be_an_object(body):
    with pytest.raises(MetadataError) as err:
        await fetch(serving(json.dumps(body)))
    assert err.value.code == "invalid_document"


async def test_minimal_document_and_ignored_properties():
    minimal = {"client_id": URL, "client_name": " Kaiju ", "redirect_uris": ["https://client.example.test/cb"]}
    document = await fetch(serving({**minimal, "logo_uri": "https://evil.test/track.png",
                                    "client_uri": "http://client.example.test", "jwks_uri": "https://x.test/j",
                                    "unknown": {"deep": True}, "application_type": "native"}))
    assert document.client_name == "Kaiju" and document.client_uri is None  # non-https client_uri dropped
    assert document.document == {"client_name": "Kaiju", "redirect_uris": ["https://client.example.test/cb"],
                                 "grant_types": ["authorization_code"], "application_type": "native"}


@pytest.mark.parametrize("header,expected", [
    (None, 3600), ("", 3600), ("public", 3600), ("max-age=7200", 7200), ("public, max-age=600", 600),
    ("max-age=5", 300), ("max-age=0", 300), ("max-age=99999999", 86400), ("no-store", 300),
    ("no-cache, max-age=7200", 300), ("s-maxage=10", 3600), ("max-age=abc", 3600), ('max-age="900"', 900),
])
def test_cache_lifetime_respects_headers_within_bounds(header, expected):
    assert cm.cache_seconds(header) == expected


async def test_test_stack_origin_is_fetched_as_written_and_only_that_origin():
    seen = []
    dep = deployment(test_insecure_origins=("http://127.0.0.1:8931",))
    url = "http://127.0.0.1:8931/client.json"
    document = await fetch(serving({**DOC, "client_id": url}, seen=seen), url=url, dep=dep)
    assert document.client_id == url and str(seen[0].url) == url
    assert cm.is_document_client_id(url, dep) and not cm.is_document_client_id(url, deployment())
    for other in ("http://127.0.0.1:8932/client.json", "http://127.0.0.1/client.json",
                  "http://127.0.0.1:8931", "http://127.0.0.1:8931/c?x=1", "http://u@127.0.0.1:8931/c"):
        assert not cm.is_document_client_id(other, dep)
        with pytest.raises(MetadataError):
            await fetch(serving(), url=other, dep=dep)
