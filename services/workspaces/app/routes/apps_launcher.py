"""App launcher — every deployed Application as a tile (apps.foundry.<domain>).

One request returns the whole grid: the caller's visible Application Runtimes
plus, where we can get one, the app's own favicon inlined as a data URI. The
icons are fetched IN-CLUSTER (workspace Services are reachable from the
catalyst namespace) because the public app hosts sit behind forward-auth, so a
browser could never load them directly.

Icon fetching is best-effort and cached: a slow or icon-less app costs the page
nothing beyond its own tile falling back to a monogram.
"""

import asyncio
import base64
import os
import re
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from ..auth import CatalystUser, require_user
from ..http_client import get_client

router = APIRouter(prefix="/apps")

COMPUTE_SERVICE_URL = os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000").rstrip("/")
APPS_BASE_DOMAIN = os.getenv("APPS_BASE_DOMAIN", "app.foundry.atom.splittingatom.io")

ICON_TIMEOUT_SECONDS = 2.0
ICON_MAX_BYTES = 96 * 1024
ICON_CACHE_TTL = 600.0
# Misses expire far sooner than hits: an app that was still warming (or had
# just been redeployed) should get another chance in a minute, not ten.
ICON_MISS_TTL = 60.0
ICON_CACHE_MAX = 256

# id -> (expires_at, data_uri | None). None is cached too: a repeat miss
# should cost one dict lookup, not another round of fetches.
_icon_cache: "dict[str, tuple[float, str | None]]" = {}

_LINK_ICON = re.compile(
    r"""<link[^>]+rel=["'][^"']*\bicon\b[^"']*["'][^>]*>""", re.I)
_HREF = re.compile(r"""href=["']([^"']+)["']""", re.I)


def _cache_get(runtime_id: str) -> "tuple[bool, str | None]":
    entry = _icon_cache.get(runtime_id)
    if entry and entry[0] > time.monotonic():
        return True, entry[1]
    return False, None


def _cache_put(runtime_id: str, data_uri: "str | None") -> None:
    if len(_icon_cache) >= ICON_CACHE_MAX:
        # Cheap eviction: drop whatever expires soonest.
        oldest = min(_icon_cache, key=lambda k: _icon_cache[k][0])
        _icon_cache.pop(oldest, None)
    ttl = ICON_CACHE_TTL if data_uri else ICON_MISS_TTL
    _icon_cache[runtime_id] = (time.monotonic() + ttl, data_uri)


def _as_data_uri(content: bytes, content_type: str) -> "str | None":
    if not content or len(content) > ICON_MAX_BYTES:
        return None
    kind = (content_type or "").split(";")[0].strip().lower()
    if not kind.startswith("image/") and kind != "image/x-icon":
        return None
    return f"data:{kind};base64,{base64.b64encode(content).decode()}"


async def _fetch_icon(client: httpx.AsyncClient, base: str) -> "str | None":
    """/favicon.ico first, then whatever <link rel=icon> the page declares."""
    try:
        resp = await client.get(f"{base}/favicon.ico")
        if resp.status_code == 200:
            icon = _as_data_uri(resp.content, resp.headers.get("content-type", ""))
            if icon:
                return icon
    except httpx.HTTPError:
        return None

    try:
        page = await client.get(base + "/")
        if page.status_code != 200:
            return None
        match = _LINK_ICON.search(page.text[:200_000])
        if not match:
            return None
        href_match = _HREF.search(match.group(0))
        if not href_match:
            return None
        href = href_match.group(1).strip()
        if href.startswith(("http://", "https://", "data:")):
            # Absolute or already-inline: only inline data URIs are usable
            # (an external URL would leave the browser to fetch it).
            return href if href.startswith("data:") else None
        icon_resp = await client.get(f"{base}/{href.lstrip('/')}")
        if icon_resp.status_code != 200:
            return None
        return _as_data_uri(icon_resp.content, icon_resp.headers.get("content-type", ""))
    except httpx.HTTPError:
        return None


async def _icon_for(runtime: dict) -> "str | None":
    runtime_id = str(runtime.get("id") or "")
    hit, cached = _cache_get(runtime_id)
    if hit:
        return cached
    slug, namespace = runtime.get("slug"), runtime.get("namespace")
    if not (slug and namespace):
        return None
    base = f"http://ws-{slug}.{namespace}.svc.cluster.local:80"
    async with httpx.AsyncClient(
            timeout=ICON_TIMEOUT_SECONDS, follow_redirects=True) as client:
        icon = await _fetch_icon(client, base)
    _cache_put(runtime_id, icon)
    return icon


def _tile(runtime: dict, icon: "str | None") -> dict:
    subdomain = runtime.get("subdomain") or ""
    # Runtime names are "<workspace>-<project>--<label>"; show the label as the
    # app name and keep the project for the subtitle.
    name = str(runtime.get("name") or "")
    label = name.split("--", 1)[1] if "--" in name else name
    project = name.split("--", 1)[0] if "--" in name else ""
    return {
        "id": runtime.get("id"),
        "name": label.replace("-", " ").strip() or subdomain or "app",
        "project": project.replace("-", " / ", 1) if project else "",
        "subdomain": subdomain,
        "url": f"https://{subdomain}.{APPS_BASE_DOMAIN}" if subdomain else None,
        "status": runtime.get("status"),
        "status_message": runtime.get("status_message") or "",
        "access_tier": runtime.get("access_tier"),
        "owner": runtime.get("owner_name") or "",
        "mine": bool(runtime.get("mine")),
        "icon": icon,
    }


@router.get("")
async def list_apps(request: Request, user: CatalystUser = Depends(require_user)):
    """Every Application Runtime the caller can see, ready for the tile grid."""
    token = request.headers.get("Authorization", "")
    try:
        resp = await get_client().get(
            f"{COMPUTE_SERVICE_URL}/runtimes", params={"all": "true"},
            headers={"Authorization": token}, timeout=30)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="compute service unavailable")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code,
                            detail="could not list applications")

    runtimes = [r for r in resp.json() if r.get("type") == "application"]
    ready = [r for r in runtimes if r.get("status") == "ready"]
    icons = await asyncio.gather(
        *(_icon_for(r) for r in ready), return_exceptions=True)
    by_id = {str(r.get("id")): (i if isinstance(i, str) else None)
             for r, i in zip(ready, icons)}

    tiles = [_tile(r, by_id.get(str(r.get("id")))) for r in runtimes]
    tiles.sort(key=lambda t: (t["status"] != "ready", t["name"].lower()))
    return {"apps": tiles, "base_domain": APPS_BASE_DOMAIN}
