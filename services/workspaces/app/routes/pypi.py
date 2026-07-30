"""PyPI version lookup for the Packages page.

The UI calls ``GET /pypi/{name}/versions`` while a user is adding a python
library to a package bundle, and renders the result as a version dropdown
("latest" + every release). The BFF proxies pypi.org's JSON API so the
browser never needs direct internet access, and caches responses briefly —
version lists only grow, and a short TTL keeps "latest" honest.
"""

import re
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from packaging.version import InvalidVersion, Version

from ..auth import CatalystUser, require_user
from ..http_client import get_client

router = APIRouter()

PYPI_URL = "https://pypi.org/pypi"
PYPI_TIMEOUT_SECONDS = 15
CACHE_TTL_SECONDS = 600
CACHE_MAX_ENTRIES = 256

# PEP 508 project name (letters/digits, separated by . _ -)
_NAME_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?$")

# normalized name -> (expires_at_monotonic, payload)
_cache: dict[str, tuple[float, dict]] = {}


def _normalize(name: str) -> str:
    """PEP 503 name normalization (pypi.org 301-redirects anything else)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _installable_versions(releases: dict) -> list[str]:
    """Release versions with at least one non-yanked file, newest first."""
    keyed: list[tuple[Version, str]] = []
    for version, files in releases.items():
        if not any(not f.get("yanked", False) for f in files):
            continue
        try:
            keyed.append((Version(version), version))
        except InvalidVersion:
            continue  # junk uploads predating PEP 440 enforcement
    return [v for _, v in sorted(keyed, key=lambda kv: kv[0], reverse=True)]


@router.get("/pypi/{name}/versions")
async def pypi_versions(name: str, request: Request,
                        user: CatalystUser = Depends(require_user)):
    if not _NAME_RE.match(name):
        raise HTTPException(status_code=400, detail="invalid package name")
    normalized = _normalize(name)

    cached = _cache.get(normalized)
    if cached and cached[0] > time.monotonic():
        return cached[1]

    try:
        resp = await get_client().get(f"{PYPI_URL}/{normalized}/json",
                                      timeout=PYPI_TIMEOUT_SECONDS)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="PyPI unavailable")
    if resp.status_code == 404:
        raise HTTPException(status_code=404,
                            detail=f"package '{normalized}' not found on PyPI")
    if resp.status_code >= 400:
        raise HTTPException(status_code=502,
                            detail=f"PyPI error ({resp.status_code})")

    data = resp.json()
    payload = {
        "name": data.get("info", {}).get("name", normalized),
        "latest": data.get("info", {}).get("version"),
        "versions": _installable_versions(data.get("releases", {})),
    }

    if len(_cache) >= CACHE_MAX_ENTRIES:
        _cache.pop(next(iter(_cache)))
    _cache[normalized] = (time.monotonic() + CACHE_TTL_SECONDS, payload)
    return payload
