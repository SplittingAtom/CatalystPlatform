"""No page of the console or of the Foundry portal renders in another site's frame (CAT-363)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")


def _header_rules(config: str) -> list[dict]:
    """What ``headers()`` returns, by running that one function of the config."""
    source = (ROOT / config).read_text()
    body = re.search(r"async headers\(\) \{\n(.*?)\n  \},\n", source, re.S)
    assert body, f"{config} sets no headers"
    script = f"(async () => {{ {body.group(1)} }})().then(r => console.log(JSON.stringify(r)))"
    return json.loads(subprocess.run([NODE, "-e", script], check=True, capture_output=True, text=True).stdout)


def _headers(rules: list[dict], path: str) -> dict[str, str]:
    """Next.js applies every rule that matches; the last one wins for a key."""
    found = {}
    for rule in rules:
        prefix, wildcard, _ = rule["source"].partition("/:path*")
        assert wildcard, "the test only knows /prefix/:path*"
        if path == prefix or path.startswith(prefix + "/"):
            found.update({h["key"].lower(): h["value"] for h in rule["headers"]})
    return found


@pytest.mark.skipif(NODE is None, reason="needs node")
@pytest.mark.parametrize("config, paths", [
    ("ui/next.config.ts", ["/", "/login", "/user-management", "/configurations", "/oauth/authorize"]),
    ("apps/workspaces/next.config.ts", ["/", "/runtimes", "/runtimes/1/open", "/projects/a/b", "/settings"]),
])
def test_every_page_refuses_to_be_framed(config, paths):
    rules = _header_rules(config)
    for path in paths:
        headers = _headers(rules, path)
        assert headers["content-security-policy"] == "frame-ancestors 'none'", path
        assert headers["x-frame-options"] == "DENY", path


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_the_consent_page_still_sends_no_referrer():
    rules = _header_rules("ui/next.config.ts")
    assert _headers(rules, "/oauth/authorize")["referrer-policy"] == "no-referrer"
    assert "referrer-policy" not in _headers(rules, "/login")
