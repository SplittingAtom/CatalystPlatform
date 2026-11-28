"""CAT-95: Shield policy column references are validated against table schemas."""

import pytest

from core.data_policies.schema_validation import (
    PolicyColumnError,
    extract_filter_columns,
    find_stale_policies,
    policy_column_refs,
    validate_policy_columns,
)

SCHEMAS = {
    "sales.raw.orders": ["order_id", "product", "Amount"],
    "sales.raw.items": ["item_id", "product", "region"],
    "hr.core.people": ["id", "email"],
}


def _lookup():
    return list(SCHEMAS), lambda ident: SCHEMAS[ident]


class TestExtractFilterColumns:
    def test_simple_and_case_insensitive(self):
        assert extract_filter_columns("Region = 'x' AND amount > 1") == {"region", "amount"}

    def test_qualified_and_quoted(self):
        assert extract_filter_columns('t.region = \'x\' AND "Order_Id" = 1') == {"region", "order_id"}

    def test_placeholders_are_not_columns(self):
        assert extract_filter_columns("email = ${user.email} AND grp IN ${user.groups}") == {"email", "grp"}

    def test_subquery_columns_are_ignored(self):
        assert extract_filter_columns("a IN (SELECT b FROM other)") == {"a"}

    def test_unparseable_expression_raises(self):
        with pytest.raises(ValueError):
            extract_filter_columns("region = = 'x'")


class TestPolicyColumnRefs:
    def test_masking(self):
        assert policy_column_refs("masking", ["Email", "ssn"], None) == {"email", "ssn"}

    def test_row_filter(self):
        assert policy_column_refs("row_filter", [], "region = 'x'") == {"region"}

    def test_access_has_none(self):
        assert policy_column_refs("access", [], None) == set()


class TestValidatePolicyColumns:
    def test_valid_filter_passes(self):
        validate_policy_columns("row_filter", "sales", "raw", "orders", [], "product = 'x'", *_lookup())

    def test_missing_column_names_column_and_table(self):
        with pytest.raises(PolicyColumnError) as exc:
            validate_policy_columns("row_filter", "sales", "raw", "orders", [], "region = 'x'", *_lookup())
        assert exc.value.problems == {"sales.raw.orders": ["region"]}
        assert "region" in str(exc.value) and "sales.raw.orders" in str(exc.value)

    def test_wildcard_pattern_checks_every_matching_table(self):
        with pytest.raises(PolicyColumnError) as exc:
            validate_policy_columns("row_filter", "sales", "raw", "*", [], "region = 'x'", *_lookup())
        assert exc.value.problems == {"sales.raw.orders": ["region"]}

    def test_masking_columns_validated(self):
        with pytest.raises(PolicyColumnError) as exc:
            validate_policy_columns("masking", "hr", "*", "*", ["email", "ssn"], None, *_lookup())
        assert exc.value.problems == {"hr.core.people": ["ssn"]}

    def test_no_matching_tables_passes(self):
        validate_policy_columns("row_filter", "nope", "*", "*", [], "zzz = 1", *_lookup())

    def test_access_policy_not_checked(self):
        validate_policy_columns("access", "sales", "raw", "orders", [], None, *_lookup())

    def test_unparseable_filter_is_policy_error(self):
        with pytest.raises(PolicyColumnError):
            validate_policy_columns("row_filter", "sales", "raw", "orders", [], "region = = 'x'", *_lookup())


class TestFindStalePolicies:
    def test_flags_only_broken_enabled_policies(self):
        policies = [
            {"id": "1", "name": "bad", "policy_type": "row_filter", "catalog_pattern": "sales",
             "namespace_pattern": "raw", "table_pattern": "orders", "masking_columns": [],
             "filter_expression": "region = 'x'", "is_enabled": True},
            {"id": "2", "name": "ok", "policy_type": "row_filter", "catalog_pattern": "sales",
             "namespace_pattern": "raw", "table_pattern": "orders", "masking_columns": [],
             "filter_expression": "product = 'x'", "is_enabled": True},
            {"id": "3", "name": "off", "policy_type": "row_filter", "catalog_pattern": "sales",
             "namespace_pattern": "raw", "table_pattern": "orders", "masking_columns": [],
             "filter_expression": "region = 'x'", "is_enabled": False},
            {"id": "4", "name": "acc", "policy_type": "access", "catalog_pattern": "*",
             "namespace_pattern": "*", "table_pattern": "*", "masking_columns": [],
             "filter_expression": None, "is_enabled": True},
        ]
        stale = find_stale_policies(policies, *_lookup())
        assert [s["policy_id"] for s in stale] == ["1"]
        assert stale[0]["problems"] == {"sales.raw.orders": ["region"]}
