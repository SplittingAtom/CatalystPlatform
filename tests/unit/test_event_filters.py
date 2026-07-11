"""Unit tests for core/event_filters.py — subject-level glob filters."""

import pytest

from core.event_filters import matches_subject_filters, validate_subject_filters


SUBJECT = {
    "type": "table",
    "identifier": "baseball.mlb_raw.batting",
    "catalog": "baseball",
    "namespace": "mlb_raw",
}


class TestMatchesSubjectFilters:
    @pytest.mark.parametrize("filters,expected", [
        ({}, True),
        (None, True),
        ({"subject_catalog": "baseball"}, True),
        ({"subject_catalog": "football"}, False),
        ({"subject_namespace": "mlb*"}, True),
        ({"subject_namespace": "nfl*"}, False),
        ({"subject_identifier": "baseball.*"}, True),
        ({"subject_identifier": "baseball.mlb_raw.*"}, True),
        ({"subject_identifier": "*.batting"}, True),
        ({"subject_type": "table"}, True),
        ({"subject_type": "view"}, False),
        # AND semantics: every present key must match
        ({"subject_catalog": "baseball", "subject_namespace": "nfl*"}, False),
        ({"subject_catalog": "baseball", "subject_namespace": "mlb*"}, True),
    ])
    def test_glob_matrix(self, filters, expected):
        assert matches_subject_filters(filters, SUBJECT) is expected

    def test_unknown_keys_ignored(self):
        assert matches_subject_filters({"bogus": "x"}, SUBJECT) is True

    def test_missing_subject_field_fails_specific_filter(self):
        assert matches_subject_filters(
            {"subject_catalog": "baseball"}, {"type": "table"}
        ) is False
        # ...but a match-anything glob still passes
        assert matches_subject_filters(
            {"subject_catalog": "*"}, {"type": "table"}
        ) is True

    def test_jsonb_string_filters_parsed(self):
        assert matches_subject_filters(
            '{"subject_catalog": "baseball"}', SUBJECT
        ) is True
        assert matches_subject_filters(
            '{"subject_catalog": "football"}', SUBJECT
        ) is False
        assert matches_subject_filters("not-json", SUBJECT) is True


class TestValidateSubjectFilters:
    def test_valid(self):
        filters = {"subject_catalog": "baseball", "subject_identifier": "*.batting"}
        assert validate_subject_filters(filters) == filters

    def test_unknown_key_rejected(self):
        with pytest.raises(ValueError, match="Unknown filter keys"):
            validate_subject_filters({"actor_id": "x"})

    def test_non_string_value_rejected(self):
        with pytest.raises(ValueError, match="non-empty glob string"):
            validate_subject_filters({"subject_catalog": 42})

    def test_empty_value_rejected(self):
        with pytest.raises(ValueError, match="non-empty glob string"):
            validate_subject_filters({"subject_catalog": ""})

    def test_subscription_model_applies_validation(self):
        from models.event_subscriptions import SubscriptionCreate

        with pytest.raises(ValueError):
            SubscriptionCreate(
                delivery="sse",
                streams=["events:catalog"],
                filters={"nope": "x"},
            )

        sub = SubscriptionCreate(
            delivery="sse",
            streams=["events:catalog"],
            filters={"subject_namespace": "mlb*"},
        )
        assert sub.filters == {"subject_namespace": "mlb*"}
