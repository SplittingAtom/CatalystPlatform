"""Router translation: JSON records ⇄ V2 (spec fb278c86 D9)."""

import pytest

from services.serving.router.translate import (TranslationError, openapi_for,
                                               records_to_v2,
                                               v2_to_predictions)

SIG = {
    "inputs": [
        {"name": "age", "type": "double"},
        {"name": "fare", "type": "double"},
        {"name": "sex", "type": "long"},
        {"name": "cabin", "type": "string"},
    ],
    "outputs": [{"type": "double"}],
}

GOOD = [
    {"age": 22.0, "fare": 7.25, "sex": 0, "cabin": "C85"},
    {"age": 38, "fare": 71.28, "sex": 1, "cabin": "B5"},
]


class TestRecordsToV2:
    def test_batch_shape_and_order(self):
        v2 = records_to_v2(GOOD, SIG)
        assert v2["parameters"]["content_type"] == "pd"
        by_name = {i["name"]: i for i in v2["inputs"]}
        assert by_name["age"]["data"] == [22.0, 38.0]
        assert by_name["age"]["shape"] == [2, 1]
        assert by_name["age"]["datatype"] == "FP64"
        assert by_name["sex"]["datatype"] == "INT64"
        assert by_name["cabin"]["datatype"] == "BYTES"

    def test_unknown_column_named(self):
        with pytest.raises(TranslationError) as e:
            records_to_v2([{**GOOD[0], "fooo": 1}], SIG)
        assert "'fooo'" in str(e.value)

    def test_missing_column_named(self):
        record = {k: v for k, v in GOOD[0].items() if k != "fare"}
        with pytest.raises(TranslationError) as e:
            records_to_v2([record], SIG)
        assert "'fare'" in str(e.value)

    def test_wrong_type_named(self):
        with pytest.raises(TranslationError) as e:
            records_to_v2([{**GOOD[0], "age": "old"}], SIG)
        assert "'age'" in str(e.value) and "double" in str(e.value)

    def test_null_named(self):
        with pytest.raises(TranslationError) as e:
            records_to_v2([{**GOOD[0], "cabin": None}], SIG)
        assert "'cabin'" in str(e.value)

    def test_int_accepted_for_double(self):
        v2 = records_to_v2([{**GOOD[0], "age": 22}], SIG)
        assert {i["name"]: i for i in v2["inputs"]}["age"]["data"] == [22.0]

    def test_float_rejected_for_long(self):
        with pytest.raises(TranslationError) as e:
            records_to_v2([{**GOOD[0], "sex": 0.5}], SIG)
        assert "'sex'" in str(e.value)

    def test_empty_batch_rejected(self):
        with pytest.raises(TranslationError):
            records_to_v2([], SIG)

    def test_non_array_rejected(self):
        with pytest.raises(TranslationError):
            records_to_v2({"age": 1}, SIG)

    def test_proba_adds_output_for_sklearn(self):
        v2 = records_to_v2(GOOD, SIG, proba=True, flavor="sklearn")
        assert v2["outputs"] == [{"name": "predict_proba"}]

    def test_proba_requests_predict_proba_for_xgboost(self):
        # MLServer serves the sklearn-wrapper XGBClassifier, whose predict
        # returns LABELS — probabilities need the explicit output.
        v2 = records_to_v2(GOOD, SIG, proba=True, flavor="xgboost")
        assert v2["outputs"] == [{"name": "predict_proba"}]

    def test_proba_rejected_for_pyfunc(self):
        with pytest.raises(TranslationError) as e:
            records_to_v2(GOOD, SIG, proba=True, flavor="pyfunc")
        assert "proba" in str(e.value)


class TestV2ToPredictions:
    def test_flat_output(self):
        preds = v2_to_predictions(
            {"outputs": [{"data": [0.1, 0.9], "shape": [2, 1]}]}, 2)
        assert preds == [0.1, 0.9]

    def test_proba_matrix_grouped_per_record(self):
        preds = v2_to_predictions(
            {"outputs": [{"data": [0.2, 0.8, 0.7, 0.3], "shape": [2, 2]}]}, 2)
        assert preds == [[0.2, 0.8], [0.7, 0.3]]

    def test_no_outputs_raises(self):
        with pytest.raises(TranslationError):
            v2_to_predictions({"outputs": []}, 1)


class TestOpenapi:
    def test_signature_drives_schema_and_auth(self):
        doc = openapi_for("acme/churn/risk", SIG, "risk", "v3", "api_key")
        schema = doc["paths"]["/acme/churn/risk/infer"]["post"]["requestBody"][
            "content"]["application/json"]["schema"]
        assert schema["items"]["required"] == ["age", "fare", "sex", "cabin"]
        assert schema["items"]["properties"]["age"] == {"type": "number"}
        assert doc["components"]["securitySchemes"]["ApiKeyAuth"]["name"] == "X-API-Key"

    def test_public_mode_drops_security(self):
        doc = openapi_for("a/b/c", SIG, "c", None, "public")
        assert "components" not in doc
