"""Model Hub observability (WS c3839763): normalization + event enrichment."""

from services.models.observability import _entry_ts_ms, _normalize
from services.models.events import ModelsEventBridge


# ── stream-entry normalization ──────────────────────────────────────────────

def test_entry_ts_ms_parses_stream_id():
    assert _entry_ts_ms("1721531999000-0") == 1721531999000
    assert _entry_ts_ms("bad") == 0
    assert _entry_ts_ms(None) == 0  # type: ignore[arg-type]


def _fields(event_type, data):
    import json
    return {"event_type": event_type, "data": json.dumps(data)}


def test_normalize_completed_maps_kind_and_debug_fields():
    rec = _normalize("100-0", _fields("models.request.completed", {
        "alias": "catalyst/code", "resolved_model": "kimi-k2.7-code:cloud",
        "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15,
        "latency_ms": 1234.5, "cache_hit": True, "workspace": "ws1",
        "instance_id": "inst-1", "status_code": 200,
    }), redact_bodies=True)
    assert rec["kind"] == "ok"
    assert rec["resolved_model"] == "kimi-k2.7-code:cloud"
    assert rec["latency_ms"] == 1234.5
    assert rec["cache_hit"] is True
    assert rec["total_tokens"] == 15
    assert rec["ts_ms"] == 100


def test_normalize_failed_maps_error_kind():
    rec = _normalize("200-0", _fields("models.request.failed", {
        "alias": "code", "status_code": 500, "error_class": "APIConnectionError",
        "error_detail": "model 'code' not found", "resolved_model": "ollama_chat/code",
    }), redact_bodies=True)
    assert rec["kind"] == "error"
    assert rec["status_code"] == 500
    assert rec["error_class"] == "APIConnectionError"
    assert "not found" in rec["error_detail"]


def test_normalize_redacts_body_preview_by_default():
    fields = _fields("models.request.completed",
                     {"alias": "catalyst/code", "body_preview": {"prompt": "secret"}})
    redacted = _normalize("1-0", fields, redact_bodies=True)
    shown = _normalize("1-0", fields, redact_bodies=False)
    assert "body_preview" not in redacted   # metadata-only default
    assert shown.get("body_preview") == {"prompt": "secret"}


# ── event enrichment (bridge emits the new debug fields) ─────────────────────

def _capture_bridge():
    bridge = ModelsEventBridge(keys_repo=None)
    published: list[tuple[str, str, dict]] = []
    bridge._publish = lambda et, sid, data: published.append((et, sid, data))  # type: ignore
    return bridge, published


def test_record_success_includes_debug_fields_and_omits_none():
    bridge, pub = _capture_bridge()
    bridge.record_success(alias="id-r0", model="catalyst/code",
                          prompt_tokens=3, completion_tokens=4,
                          resolved_model="kimi", latency_ms=99.0, cache_hit=False,
                          empty_completion=None)  # None must be omitted
    et, _sid, data = pub[0]
    assert et == "models.request.completed"
    assert data["status_code"] == 200
    assert data["resolved_model"] == "kimi"
    assert data["latency_ms"] == 99.0
    assert data["cache_hit"] is False
    assert "empty_completion" not in data   # None omitted -> stays metadata-clean
    assert data["total_tokens"] == 7


def test_record_failure_includes_error_detail_and_retry():
    bridge, pub = _capture_bridge()
    bridge.record_failure(alias="id-r0", model="catalyst/reasoning",
                          status_code=503, error_class="APIError",
                          resolved_model="deepseek", retry_after=30,
                          error_detail="upstream down")
    et, _sid, data = pub[0]
    assert et == "models.request.failed"
    assert data["retry_after"] == 30
    assert data["error_detail"] == "upstream down"
    assert data["resolved_model"] == "deepseek"


def test_record_failure_429_is_aggregated_not_published():
    bridge, pub = _capture_bridge()
    bridge.record_failure(alias="id-r0", model="catalyst/code",
                          status_code=429, error_class="RateLimitError")
    assert pub == []   # rate limits are bucketed, not per-request events
