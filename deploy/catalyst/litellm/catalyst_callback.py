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
# Full prompt/response previews are OFF by default (metadata-only). An operator
# opts in per deployment; previews are redacted + truncated before they leave
# this process (WS c3839763 ac-5).
_CAPTURE_BODIES = os.getenv("MODELS_CAPTURE_BODIES", "").strip().lower() in ("1", "true", "yes", "on")
_PREVIEW_MAX = 200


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


def _resolved_model(kwargs: dict) -> str:
    """The actual backing model the group routed to (vs the alias group).
    Catches the alias-not-found / wildcard mis-route class."""
    slo = _slo(kwargs)
    m = slo.get("model") or (kwargs.get("litellm_params") or {}).get("model") or ""
    return str(m)


def _latency_ms(start_time, end_time, kwargs: dict):
    try:
        if start_time is not None and end_time is not None:
            return round((end_time - start_time).total_seconds() * 1000.0, 1)
    except Exception:
        pass
    rt = _slo(kwargs).get("response_time")
    try:
        return round(float(rt) * 1000.0, 1) if rt is not None else None
    except Exception:
        return None


def _content(response_obj) -> str:
    try:
        ch = (response_obj or {}).get("choices") if isinstance(response_obj, dict) \
            else getattr(response_obj, "choices", None)
        if not ch:
            return ""
        first = ch[0]
        msg = first.get("message") if isinstance(first, dict) else getattr(first, "message", None)
        c = (msg.get("content") if isinstance(msg, dict) else getattr(msg, "content", None)) or ""
        return c if isinstance(c, str) else ""
    except Exception:
        return ""


def _redact(text: str) -> str:
    """Truncate + strip anything that looks like a key/token before a preview
    ever leaves this process."""
    import re
    if not text:
        return ""
    t = re.sub(r"(sk|pk|hdn|gsk|xox[a-z])[-_][A-Za-z0-9_\-]{6,}", "[REDACTED]", text)
    return t[:_PREVIEW_MAX]


def _body_preview(kwargs: dict, response_obj) -> "dict | None":
    if not _CAPTURE_BODIES:
        return None
    try:
        msgs = kwargs.get("messages") or []
        last_user = ""
        for m in reversed(msgs):
            if (m.get("role") if isinstance(m, dict) else None) == "user":
                last_user = m.get("content") if isinstance(m.get("content"), str) else ""
                break
        return {"prompt": _redact(last_user), "completion": _redact(_content(response_obj))}
    except Exception:
        return None


class CatalystCallback(CustomLogger):
    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):
        slo = _slo(kwargs)
        completion_tokens = slo.get("completion_tokens", 0) or 0
        _post({
            "kind": "success",
            "alias": _alias(kwargs),
            "model": _model_group(kwargs),
            "prompt_tokens": slo.get("prompt_tokens", 0),
            "completion_tokens": completion_tokens,
            "resolved_model": _resolved_model(kwargs),
            "latency_ms": _latency_ms(start_time, end_time, kwargs),
            "cache_hit": bool(slo.get("cache_hit")),
            # tokens counted but no text came back (the gpt-oss reasoning-first
            # / streaming empty-content gotcha) — a distinct debug signal.
            "empty_completion": bool(int(completion_tokens or 0) > 0 and not _content(response_obj)),
            "body_preview": _body_preview(kwargs, response_obj),
        })

    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):
        exc = kwargs.get("exception")
        error_class = type(exc).__name__ if exc is not None else ""
        status = getattr(exc, "status_code", None) or 0
        retry_after = None
        try:
            hdrs = getattr(exc, "headers", None) or {}
            ra = hdrs.get("retry-after") or hdrs.get("Retry-After")
            retry_after = int(ra) if ra is not None else None
        except Exception:
            retry_after = None
        _post({
            "kind": "failure",
            "alias": _alias(kwargs),
            "model": _model_group(kwargs),
            "status_code": int(status) if status else 0,
            "error_class": error_class,
            "resolved_model": _resolved_model(kwargs),
            "latency_ms": _latency_ms(start_time, end_time, kwargs),
            "retry_after": retry_after,
            "error_detail": _redact(str(exc))[:300] if exc is not None else "",
        })


proxy_handler_instance = CatalystCallback()
