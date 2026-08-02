"""JSON-records ⇄ Open Inference Protocol V2 translation (spec fb278c86 D9).

Wire contract (permanent once shipped):
  request:  ``[{"col": value, ...}, ...]`` — the array IS the batch
  response: ``{"predictions": [...], "model_version": "vN", "request_id": "..."}``
            (responses mirror request index order)

Malformed input fails with a 400 NAMING the offending column. ``?proba=true``
requests classifier probabilities (flavor-aware: sklearn/lightgbm expose a
``predict_proba`` V2 output; xgboost boosters already emit probabilities from
``predict``; pyfunc has no probability surface).
"""

from __future__ import annotations

from typing import Any, Optional

_V2_DATATYPES = {
    "double": "FP64",
    "float": "FP32",
    "long": "INT64",
    "integer": "INT32",
    "boolean": "BOOL",
    "string": "BYTES",
}

_NUMERIC_TYPES = {"double", "float", "long", "integer"}


class TranslationError(Exception):
    """Maps to a 400 with a column-level message."""


def signature_columns(signature: "dict | None") -> list[dict]:
    cols = (signature or {}).get("inputs") or []
    return [c for c in cols if isinstance(c, dict) and c.get("name")]


def _coerce(value: Any, col_name: str, col_type: str, row: int) -> Any:
    if value is None:
        raise TranslationError(
            f"column '{col_name}' is null in record {row} — nulls are not "
            "accepted; impute before calling")
    try:
        if col_type in ("double", "float"):
            if isinstance(value, bool):
                raise ValueError
            return float(value)
        if col_type in ("long", "integer"):
            if isinstance(value, bool):
                raise ValueError
            if isinstance(value, float) and not value.is_integer():
                raise ValueError
            return int(value)
        if col_type == "boolean":
            if not isinstance(value, bool):
                raise ValueError
            return value
        return str(value)
    except (TypeError, ValueError):
        raise TranslationError(
            f"column '{col_name}' in record {row} must be of type {col_type} "
            f"(got {type(value).__name__}: {value!r})")


def records_to_v2(
    records: Any, signature: "dict | None", *,
    proba: bool = False, flavor: str = "",
) -> dict:
    """Validate a JSON-records batch against the signature and build the V2
    inference payload (one tensor per column, pandas content-type)."""
    if not isinstance(records, list) or not records:
        raise TranslationError(
            "request body must be a non-empty JSON array of records: "
            '[{"col": value, ...}, ...]')
    cols = signature_columns(signature)
    if not cols:
        raise TranslationError("this model version has no input signature")
    if proba and flavor == "pyfunc":
        raise TranslationError(
            "?proba=true is not supported for pyfunc models (no "
            "probability surface)")

    expected = {c["name"] for c in cols}
    columns: dict[str, list] = {c["name"]: [] for c in cols}
    for i, record in enumerate(records):
        if not isinstance(record, dict):
            raise TranslationError(f"record {i} is not a JSON object")
        unknown = set(record) - expected
        if unknown:
            name = sorted(unknown)[0]
            raise TranslationError(
                f"unknown column '{name}' in record {i} — expected columns: "
                f"{', '.join(sorted(expected))}")
        for col in cols:
            name = col["name"]
            if name not in record:
                raise TranslationError(
                    f"missing column '{name}' in record {i}")
            columns[name].append(
                _coerce(record[name], name, str(col.get("type", "string")), i))

    n = len(records)
    payload: dict = {
        "parameters": {"content_type": "pd"},
        "inputs": [
            {
                "name": col["name"],
                "shape": [n, 1],
                "datatype": _V2_DATATYPES.get(str(col.get("type", "string")), "BYTES"),
                "data": columns[col["name"]],
                "parameters": {"content_type": "np"},
            }
            for col in cols
        ],
    }
    # Every flavor-native runtime exposes predict_proba for classifiers, and
    # all three need it: even xgboost, whose MLServer runtime serves the
    # sklearn-wrapper classifier (predict = LABELS, not probabilities).
    if proba and flavor in ("xgboost", "sklearn", "lightgbm"):
        payload["outputs"] = [{"name": "predict_proba"}]
    return payload


def v2_to_predictions(v2_response: dict, batch_size: int) -> list:
    """Flatten the first V2 output back into per-record predictions,
    mirroring request order. Multi-dimensional outputs (e.g. predict_proba
    [n, k]) come back as one list per record."""
    outputs = v2_response.get("outputs") or []
    if not outputs:
        raise TranslationError("model returned no outputs")
    out = outputs[0]
    data = out.get("data")
    shape = out.get("shape") or [batch_size]
    if not isinstance(data, list):
        raise TranslationError("model returned a malformed output tensor")
    per_record = 1
    if len(shape) >= 2 and shape[0] == batch_size:
        per_record = max(1, int(len(data) / max(1, batch_size)))
    if per_record == 1:
        return list(data[:batch_size]) if batch_size else list(data)
    return [data[i * per_record:(i + 1) * per_record] for i in range(batch_size)]


def openapi_for(path: str, signature: "dict | None", model: str,
                version: Optional[str], auth_mode: str) -> dict:
    """OpenAPI document generated from the signature (D19)."""
    cols = signature_columns(signature)
    properties = {
        c["name"]: {
            "type": {"double": "number", "float": "number", "long": "integer",
                     "integer": "integer", "boolean": "boolean"}.get(
                         str(c.get("type", "string")), "string")
        }
        for c in cols
    }
    record_schema = {
        "type": "object",
        "properties": properties,
        "required": [c["name"] for c in cols],
        "additionalProperties": False,
    }
    security = [] if auth_mode == "public" else [{"ApiKeyAuth": []}]
    doc: dict = {
        "openapi": "3.0.3",
        "info": {
            "title": f"{model} — Catalyst Model Serving",
            "version": version or "v?",
            "description": "JSON-records inference endpoint. The request "
                           "array is the batch; responses mirror index order.",
        },
        "paths": {
            f"/{path}/infer": {
                "post": {
                    "summary": "Run inference",
                    "parameters": [{
                        "name": "proba", "in": "query", "required": False,
                        "schema": {"type": "boolean"},
                        "description": "Return classifier probabilities",
                    }],
                    "requestBody": {"required": True, "content": {
                        "application/json": {"schema": {
                            "type": "array", "items": record_schema}}}},
                    "responses": {
                        "200": {"description": "Predictions", "content": {
                            "application/json": {"schema": {
                                "type": "object",
                                "properties": {
                                    "predictions": {"type": "array"},
                                    "model_version": {"type": "string"},
                                    "request_id": {"type": "string"},
                                }}}}},
                        "400": {"description": "Malformed input (names the offending column)"},
                        "401": {"description": "Missing/invalid API key"},
                        "429": {"description": "Per-key rate limit exceeded"},
                    },
                    "security": security,
                }
            }
        },
    }
    if security:
        doc["components"] = {"securitySchemes": {"ApiKeyAuth": {
            "type": "apiKey", "in": "header", "name": "X-API-Key"}}}
    return doc
