"""Models adapter API surface: catalog + usage.

All authorization decisions for the Models feature live in this service
(spec: BFF stays a thin proxy) so future MCP/CLI consumers inherit
identical enforcement. v1 policy: any authenticated identity (JWT or
service-account key) may read the catalog and usage surfaces.
"""

import logging

from fastapi import APIRouter, Depends, Request

from api.middleware.auth import get_current_user
from models.auth import CurrentUser

logger = logging.getLogger(__name__)

router = APIRouter(tags=["models"])

# The four stable aliases (spec decision). Backing models come live from
# the gateway; this map carries what the gateway doesn't know — the tier
# story shown in the catalog.
ALIAS_TIERS = {
    "catalyst/fast": {
        "tier": "small",
        "description": "Low-latency small tier for everyday completions and notebook loops.",
    },
    "catalyst/reasoning": {
        "tier": "large",
        "description": "Large tier for deep reasoning and hard analytical work.",
    },
    "catalyst/code": {
        "tier": "agentic-coding",
        "description": "Agentic coding tier — the default model for agents and Claude Code.",
    },
    "catalyst/embed": {
        "tier": "embeddings",
        "description": "Embeddings. Requires a local provider — Ollama Cloud serves no embedding models.",
    },
}


def _get_gateway(request: Request):
    return request.app.state.gateway


@router.get("/models")
async def list_models(
    request: Request,
    user: CurrentUser = Depends(get_current_user),
):
    """The four catalyst/* aliases with live backing model + gateway health."""
    gateway = _get_gateway(request)
    alive = await gateway.alive()
    backing: dict[str, str] = {}
    if alive:
        try:
            for entry in await gateway.model_info():
                # "ollama_chat/gpt-oss:20b-cloud" -> "gpt-oss:20b-cloud"
                backing[entry["model_name"]] = entry["backing_model"].split("/", 1)[-1]
        except Exception as e:
            logger.warning("gateway model_info failed: %s", e)

    aliases = [
        {
            "alias": alias,
            "tier": meta["tier"],
            "description": meta["description"],
            "backing_model": backing.get(alias),
            "available": alias in backing,
        }
        for alias, meta in ALIAS_TIERS.items()
    ]
    return {
        "aliases": aliases,
        "passthrough": "*" in backing,
        "gateway": {"healthy": alive, "url": gateway.base_url},
    }


@router.get("/usage")
async def usage(user: CurrentUser = Depends(get_current_user)):
    """Usage rollups. Stub until the Event Hub bridge lands (phase 3)."""
    return {
        "available": False,
        "detail": "Usage rollups arrive with the LiteLLM callbacks -> Event Hub bridge.",
        "workspaces": [],
    }
