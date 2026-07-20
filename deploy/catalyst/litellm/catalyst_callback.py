"""LiteLLM custom callback -> Catalyst models adapter (WS 3a9ef509).

Mounted into the stock LiteLLM container via ConfigMap and referenced from
the proxy config as ``litellm_settings.callbacks:
catalyst_callback.proxy_handler_instance``. It POSTs a compact
success/failure record to the adapter, which owns attribution + Event Hub
emission. Uses only the stdlib and NEVER raises — a logging hiccup must not
affect a model request.
"""

import json
import logging
import os
import urllib.request

from litellm.integrations.custom_logger import CustomLogger

logger = logging.getLogger("catalyst_callback")

_URL = os.getenv("CATALYST_MODELS_CALLBACK_URL", "")
_TOKEN = os.getenv("MODELS_INTERNAL_TOKEN", "")


def _post(payload: dict) -> None:
    if not _URL or not _TOKEN:
        return
    try:
        req = urllib.request.Request(
            _URL, data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "X-Internal-Token": _TOKEN},
            method="POST")
        urllib.request.urlopen(req, timeout=3).read()
    except Exception as e:  # never propagate into the request path
        logger.warning("catalyst callback post failed: %s", e)


def _slo(kwargs: dict) -> dict:
    return kwargs.get("standard_logging_object") or {}


def _alias(kwargs: dict) -> str:
    slo = _slo(kwargs)
    meta = slo.get("metadata") or {}
    if meta.get("user_api_key_alias"):
        return meta["user_api_key_alias"]
    lp_meta = (kwargs.get("litellm_params") or {}).get("metadata") or {}
    return lp_meta.get("user_api_key_alias", "") or ""


def _model_group(kwargs: dict) -> str:
    slo = _slo(kwargs)
    return slo.get("model_group") or kwargs.get("model") or ""


class CatalystCallback(CustomLogger):
    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):
        slo = _slo(kwargs)
        _post({
            "kind": "success",
            "alias": _alias(kwargs),
            "model": _model_group(kwargs),
            "prompt_tokens": slo.get("prompt_tokens", 0),
            "completion_tokens": slo.get("completion_tokens", 0),
        })

    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):
        exc = kwargs.get("exception")
        error_class = type(exc).__name__ if exc is not None else ""
        status = getattr(exc, "status_code", None) or 0
        _post({
            "kind": "failure",
            "alias": _alias(kwargs),
            "model": _model_group(kwargs),
            "status_code": int(status) if status else 0,
            "error_class": error_class,
        })


proxy_handler_instance = CatalystCallback()
