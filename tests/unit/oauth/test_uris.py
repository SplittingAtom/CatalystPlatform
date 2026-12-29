"""Client ids, redirect addresses, resources, scopes and PKCE values."""

import pytest

from core.oauth import uris


@pytest.mark.parametrize("client_id", [
    "https://app.example.com/oauth/client-metadata.json",
    "https://kaiju.example.com/v1/oauth/client-metadata.json",
    "https://claude.ai/oauth/claude-code-client-metadata",
    "https://app.example.com:8443/c",
])
def test_metadata_document_client_ids(client_id):
    assert uris.is_metadata_document_client_id(client_id)


@pytest.mark.parametrize("client_id", [
    None, 7, "", "cmcp_client_abc", "http://app.example.com/client.json",   # not https
    "https://app.example.com", "https://app.example.com/",                    # no path component
    "https://app.example.com/a/../client.json", "https://app.example.com/./c",  # dot segments
    "https://app.example.com/client.json#x", "https://app.example.com/c#",    # fragment
    "https://user:pw@app.example.com/client.json", "https://user@app.example.com/c",  # userinfo
    "https://app.example.com/client.json?v=1",                                 # query
    "https:///client.json", "https://app.example.com:99999/c", "HTTPS://app.example.com/c",
    "https://app.example.com/c d", "https://app.example.com/c\n", "https://app.example.com\\@evil.test/c",
    "https://" + "a" * 2100 + ".example.com/c",
])
def test_not_metadata_document_client_ids(client_id):
    assert not uris.is_metadata_document_client_id(client_id)


@pytest.mark.parametrize("uri", [
    "https://app.example.com/callback", "https://app.example.com/cb?x=1", "https://vscode.dev/redirect",
    "http://127.0.0.1/callback", "http://127.0.0.1:3000/callback", "http://localhost/callback",
    "http://localhost:8765/cb", "http://[::1]:9000/cb",
])
def test_acceptable_redirect_uris(uri):
    assert uris.is_acceptable_redirect_uri(uri)


@pytest.mark.parametrize("uri", [
    None, "", "http://app.example.com/callback",            # http off loopback
    "http://127.0.0.1.evil.test/callback", "http://localhost.evil.test/cb",
    "cursor://callback", "javascript:alert(1)", "data:text/html,x", "file:///etc/passwd", "/relative",
    "https://app.example.com/cb#frag", "https://u:p@app.example.com/cb", "https://app.example.com/c b",
    "https://app.example.com:bad/cb", "//app.example.com/cb",
])
def test_unacceptable_redirect_uris(uri):
    assert not uris.is_acceptable_redirect_uri(uri)


REGISTERED = ["https://app.example.com/callback", "http://localhost/callback", "http://127.0.0.1/callback"]


@pytest.mark.parametrize("requested", [
    "https://app.example.com/callback",
    "http://localhost:51234/callback", "http://127.0.0.1:8080/callback", "http://localhost/callback",
])
def test_redirect_matches_exactly_or_on_loopback_with_any_port(requested):
    assert uris.redirect_uri_matches(requested, REGISTERED)


@pytest.mark.parametrize("requested", [
    "https://app.example.com/callback/", "https://app.example.com/callback?x=1", "https://APP.example.com/callback",
    "https://app.example.com:443/callback", "https://app.example.com/Callback", "http://app.example.com/callback",
    "https://app.example.com.evil.test/callback", "https://evil.test/callback",
    "https://app.example.com:8443/callback",            # a port is only free on loopback
    "http://localhost:51234/other", "http://localhost:51234/callback?x=1", "http://[::1]:51234/callback",
    "http://localhost.evil.test:51234/callback", "https://localhost:51234/callback",
    "http://127.0.0.2:8080/callback", "http://localhost:99999/callback", "",
])
def test_redirect_mismatches(requested):
    assert not uris.redirect_uri_matches(requested, REGISTERED)


def test_loopback_port_freedom_needs_a_registered_loopback_address():
    assert not uris.redirect_uri_matches("http://localhost:5000/callback", ["https://app.example.com/callback"])
    assert uris.redirect_uri_matches("http://localhost:5000/cb", ["http://localhost:3000/cb"])


def test_redirect_host_for_display():
    assert uris.redirect_host("https://app.example.com/callback") == "app.example.com"
    assert uris.redirect_host("http://localhost:51234/callback") == "localhost:51234"
    assert uris.redirect_host("http://[::1]:9000/cb") == "[::1]:9000"
    assert uris.is_loopback_redirect("http://127.0.0.1:1/cb") and not uris.is_loopback_redirect("https://a.test/cb")


@pytest.mark.parametrize("resource,ok", [
    ("https://catalyst-api.example.com/mcp", True), ("https://mcp.example.com", True),
    ("http://127.0.0.1:8900/mcp", True), ("https://mcp.example.com/mcp#frag", False),
    ("mcp.example.com/mcp", False), ("ftp://mcp.example.com", False), ("", False), (None, False),
    ("https://mcp.example.com/m cp", False),
])
def test_resource_shape(resource, ok):
    assert uris.is_valid_resource(resource) is ok


def test_scope_parsing():
    assert uris.parse_scope(None) == () and uris.parse_scope("") == ()
    assert uris.parse_scope("write read read") == ("read", "write")
    assert uris.format_scope(["write", "read"]) == "read write"
    for bad in ("read  write", " read", "read\twrite", 're"ad', "re\\ad", 5, "x" * 2000):
        assert uris.parse_scope(bad) is None


def test_pkce_value_shapes():
    assert uris.is_code_challenge("E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM")
    assert uris.is_code_verifier("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk")
    for bad in (None, "", "short", "a" * 42, "a" * 129, "has space" + "a" * 40, "a" * 43 + "="):
        assert not uris.is_code_challenge(bad) and not uris.is_code_verifier(bad)
