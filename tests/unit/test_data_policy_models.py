"""Unit tests for core/data_policies/models.py — Pydantic models for Shield."""

from datetime import datetime

import pytest
from pydantic import ValidationError

from core.data_policies.models import (
    AuditEntry,
    AuditLogResponse,
    DataPolicy,
    EvalRequest,
    EvalResponse,
    EvalResult,
    MaskingDirective,
    PolicyCreate,
    PolicyPrincipal,
    PolicyUpdate,
    RowFilterDirective,
    TableRef,
)


# ===========================================================================
# TableRef
# ===========================================================================


class TestTableRef:
    def test_from_identifier_valid(self):
        ref = TableRef.from_identifier("baseball.mlb.batting")
        assert ref.catalog == "baseball"
        assert ref.namespace == "mlb"
        assert ref.table == "batting"

    def test_from_identifier_too_few_parts(self):
        with pytest.raises(ValueError, match="Invalid table identifier"):
            TableRef.from_identifier("only.two")

    def test_from_identifier_too_many_parts(self):
        with pytest.raises(ValueError, match="Invalid table identifier"):
            TableRef.from_identifier("a.b.c.d")

    def test_from_identifier_single_part(self):
        with pytest.raises(ValueError, match="Invalid table identifier"):
            TableRef.from_identifier("just_one")

    def test_from_identifier_empty_string(self):
        with pytest.raises(ValueError, match="Invalid table identifier"):
            TableRef.from_identifier("")

    def test_from_identifier_preserves_dots_in_error(self):
        with pytest.raises(ValueError, match="a.b"):
            TableRef.from_identifier("a.b")

    def test_construct_directly(self):
        ref = TableRef(catalog="c", namespace="n", table="t")
        assert ref.catalog == "c"

    def test_model_dump(self):
        ref = TableRef.from_identifier("c.n.t")
        d = ref.model_dump()
        assert d == {"catalog": "c", "namespace": "n", "table": "t"}


# ===========================================================================
# EvalRequest
# ===========================================================================


class TestEvalRequest:
    def test_minimal(self):
        req = EvalRequest(
            user_id="u-1",
            tables=[TableRef(catalog="c", namespace="n", table="t")],
        )
        assert req.user_id == "u-1"
        assert req.user_groups == []
        assert req.is_super_admin is False

    def test_with_all_fields(self):
        req = EvalRequest(
            user_id="u-1",
            user_groups=["g-1", "g-2"],
            is_super_admin=True,
            tables=[TableRef(catalog="c", namespace="n", table="t")],
        )
        assert req.user_groups == ["g-1", "g-2"]
        assert req.is_super_admin is True

    def test_requires_user_id(self):
        with pytest.raises(ValidationError):
            EvalRequest(tables=[TableRef(catalog="c", namespace="n", table="t")])

    def test_requires_tables(self):
        with pytest.raises(ValidationError):
            EvalRequest(user_id="u-1")


# ===========================================================================
# EvalResult
# ===========================================================================


class TestEvalResult:
    def test_allowed(self):
        r = EvalResult(table="c.n.t", allowed=True)
        assert r.allowed is True
        assert r.matched_policy is None
        assert r.denial_reason is None

    def test_denied_with_reason(self):
        r = EvalResult(
            table="c.n.t",
            allowed=False,
            matched_policy="p-1",
            denial_reason="blocked",
        )
        assert r.allowed is False
        assert r.denial_reason == "blocked"

    def test_requires_table(self):
        with pytest.raises(ValidationError):
            EvalResult(allowed=True)

    def test_requires_allowed(self):
        with pytest.raises(ValidationError):
            EvalResult(table="c.n.t")


# ===========================================================================
# MaskingDirective
# ===========================================================================


class TestMaskingDirective:
    def test_minimal(self):
        d = MaskingDirective(
            table="c.n.t", column="email", function="redact", matched_policy="p-1"
        )
        assert d.config == {}

    def test_with_config(self):
        d = MaskingDirective(
            table="c.n.t",
            column="ssn",
            function="partial",
            config={"show_last": 4},
            matched_policy="p-1",
        )
        assert d.config["show_last"] == 4

    def test_requires_all_fields(self):
        with pytest.raises(ValidationError):
            MaskingDirective(table="t", column="c", function="redact")
            # missing matched_policy


# ===========================================================================
# EvalResponse
# ===========================================================================


class TestEvalResponse:
    def test_results_only(self):
        resp = EvalResponse(
            results=[EvalResult(table="c.n.t", allowed=True)]
        )
        assert len(resp.results) == 1
        assert resp.masking == []

    def test_with_masking(self):
        resp = EvalResponse(
            results=[EvalResult(table="c.n.t", allowed=True)],
            masking=[
                MaskingDirective(
                    table="c.n.t",
                    column="email",
                    function="redact",
                    matched_policy="p-1",
                )
            ],
        )
        assert len(resp.masking) == 1

    def test_empty_results(self):
        resp = EvalResponse(results=[])
        assert resp.results == []

    def test_requires_results(self):
        with pytest.raises(ValidationError):
            EvalResponse()

    def test_with_row_filters(self):
        resp = EvalResponse(
            results=[EvalResult(table="c.n.t", allowed=True)],
            row_filters=[
                RowFilterDirective(
                    table="c.n.t",
                    expression="active = true",
                    matched_policy="p-1",
                )
            ],
        )
        assert len(resp.row_filters) == 1
        assert resp.row_filters[0].expression == "active = true"

    def test_default_row_filters(self):
        resp = EvalResponse(results=[])
        assert resp.row_filters == []

    def test_json_round_trip_with_row_filters(self):
        data = {
            "results": [{"table": "c.n.t", "allowed": True}],
            "masking": [],
            "row_filters": [
                {
                    "table": "c.n.t",
                    "expression": "dept = 'eng'",
                    "matched_policy": "p-1",
                }
            ],
        }
        resp = EvalResponse.model_validate(data)
        assert len(resp.row_filters) == 1


# ===========================================================================
# RowFilterDirective
# ===========================================================================


class TestRowFilterDirective:
    def test_basic_creation(self):
        d = RowFilterDirective(
            table="c.n.t",
            expression="active = true",
            matched_policy="p-1",
        )
        assert d.table == "c.n.t"
        assert d.expression == "active = true"
        assert d.matched_policy == "p-1"

    def test_json_round_trip(self):
        d = RowFilterDirective(
            table="c.n.t",
            expression="dept = 'eng'",
            matched_policy="p-2",
        )
        data = d.model_dump()
        d2 = RowFilterDirective.model_validate(data)
        assert d == d2

    def test_requires_all_fields(self):
        with pytest.raises(ValidationError):
            RowFilterDirective(table="c.n.t", expression="x = 1")


# ===========================================================================
# PolicyPrincipal
# ===========================================================================


class TestPolicyPrincipal:
    def test_group_principal(self):
        p = PolicyPrincipal(id=1, policy_id="p-1", group_id="g-1")
        assert p.group_id == "g-1"
        assert p.user_id is None

    def test_user_principal(self):
        p = PolicyPrincipal(id=2, policy_id="p-1", user_id="u-1")
        assert p.user_id == "u-1"
        assert p.group_id is None

    def test_requires_id_and_policy_id(self):
        with pytest.raises(ValidationError):
            PolicyPrincipal(policy_id="p-1")


# ===========================================================================
# DataPolicy
# ===========================================================================


class TestDataPolicy:
    def test_minimal(self):
        p = DataPolicy(id="p-1", name="block all")
        assert p.policy_type == "access"
        assert p.catalog_pattern == "*"
        assert p.namespace_pattern == "*"
        assert p.table_pattern == "*"
        assert p.effect == "deny"
        assert p.priority == 0
        assert p.is_enabled is True
        assert p.principals == []
        assert p.masking_columns == []
        assert p.masking_function is None
        assert p.masking_config == {}
        assert p.created_by is None
        assert p.updated_by is None
        assert p.created_at is None
        assert p.updated_at is None

    def test_with_all_fields(self):
        now = datetime(2025, 1, 15, 10, 0, 0)
        p = DataPolicy(
            id="p-1",
            name="mask emails",
            description="Mask email columns",
            policy_type="masking",
            catalog_pattern="sales",
            namespace_pattern="crm*",
            table_pattern="customers",
            effect="allow",
            priority=10,
            is_enabled=False,
            principals=[PolicyPrincipal(id=1, policy_id="p-1", group_id="g-1")],
            masking_columns=["email"],
            masking_function="redact",
            masking_config={},
            created_by="admin",
            updated_by="admin",
            created_at=now,
            updated_at=now,
        )
        assert p.description == "Mask email columns"
        assert p.priority == 10
        assert len(p.principals) == 1
        assert p.created_at == now

    def test_requires_id_and_name(self):
        with pytest.raises(ValidationError):
            DataPolicy(id="p-1")

        with pytest.raises(ValidationError):
            DataPolicy(name="test")


# ===========================================================================
# PolicyCreate
# ===========================================================================


class TestPolicyCreate:
    def test_access_policy_defaults(self):
        pc = PolicyCreate(name="block users")
        assert pc.policy_type == "access"
        assert pc.effect == "deny"
        assert pc.masking_columns == []
        assert pc.masking_function is None

    def test_masking_policy_valid(self):
        pc = PolicyCreate(
            name="mask emails",
            policy_type="masking",
            masking_columns=["email"],
            masking_function="redact",
        )
        assert pc.effect == "allow"  # validator forces allow

    def test_masking_policy_forces_effect_allow(self):
        pc = PolicyCreate(
            name="mask",
            policy_type="masking",
            masking_columns=["col"],
            masking_function="hash",
            effect="deny",  # should be overridden
        )
        assert pc.effect == "allow"

    def test_masking_policy_requires_columns(self):
        with pytest.raises(ValidationError, match="masking_columns required"):
            PolicyCreate(
                name="bad",
                policy_type="masking",
                masking_function="redact",
            )

    def test_masking_policy_requires_valid_function(self):
        with pytest.raises(ValidationError, match="masking_function must be one of"):
            PolicyCreate(
                name="bad",
                policy_type="masking",
                masking_columns=["col"],
                masking_function="invalid",
            )

    def test_masking_policy_none_function(self):
        with pytest.raises(ValidationError, match="masking_function must be one of"):
            PolicyCreate(
                name="bad",
                policy_type="masking",
                masking_columns=["col"],
                masking_function=None,
            )

    @pytest.mark.parametrize("func", ["redact", "hash", "nullify", "partial"])
    def test_all_valid_masking_functions(self, func):
        pc = PolicyCreate(
            name="test",
            policy_type="masking",
            masking_columns=["col"],
            masking_function=func,
        )
        assert pc.masking_function == func

    def test_name_min_length(self):
        with pytest.raises(ValidationError):
            PolicyCreate(name="")

    def test_name_max_length(self):
        with pytest.raises(ValidationError):
            PolicyCreate(name="x" * 256)

    def test_name_at_max_boundary(self):
        pc = PolicyCreate(name="x" * 255)
        assert len(pc.name) == 255

    def test_access_policy_ignores_masking_validator(self):
        # Access policies don't trigger masking validation
        pc = PolicyCreate(name="access", policy_type="access")
        assert pc.masking_columns == []
        assert pc.masking_function is None

    def test_with_group_and_user_ids(self):
        pc = PolicyCreate(
            name="test",
            group_ids=["g-1", "g-2"],
            user_ids=["u-1"],
        )
        assert pc.group_ids == ["g-1", "g-2"]
        assert pc.user_ids == ["u-1"]

    def test_masking_config_passed_through(self):
        pc = PolicyCreate(
            name="test",
            policy_type="masking",
            masking_columns=["ssn"],
            masking_function="partial",
            masking_config={"show_last": 4, "mask_char": "#"},
        )
        assert pc.masking_config["show_last"] == 4

    # --- Row filter policy ---

    def test_row_filter_policy_valid(self):
        pc = PolicyCreate(
            name="filter by dept",
            policy_type="row_filter",
            filter_expression="dept = 'eng'",
        )
        assert pc.effect == "allow"
        assert pc.filter_expression == "dept = 'eng'"

    def test_row_filter_requires_expression(self):
        with pytest.raises(ValidationError, match="filter_expression required"):
            PolicyCreate(name="bad", policy_type="row_filter")

    def test_row_filter_empty_expression_rejected(self):
        with pytest.raises(ValidationError, match="filter_expression required"):
            PolicyCreate(name="bad", policy_type="row_filter", filter_expression="   ")

    def test_row_filter_too_long_expression(self):
        with pytest.raises(ValidationError, match="maximum length"):
            PolicyCreate(
                name="bad",
                policy_type="row_filter",
                filter_expression="a" * 4001,
            )

    def test_row_filter_rejects_masking_columns(self):
        with pytest.raises(ValidationError, match="masking_columns not allowed"):
            PolicyCreate(
                name="bad",
                policy_type="row_filter",
                filter_expression="x = 1",
                masking_columns=["ssn"],
            )

    def test_row_filter_rejects_masking_function(self):
        with pytest.raises(ValidationError, match="masking_function not allowed"):
            PolicyCreate(
                name="bad",
                policy_type="row_filter",
                filter_expression="x = 1",
                masking_function="redact",
            )

    def test_access_rejects_filter_expression(self):
        with pytest.raises(ValidationError, match="filter_expression not allowed"):
            PolicyCreate(
                name="bad",
                policy_type="access",
                filter_expression="x = 1",
            )

    def test_masking_rejects_filter_expression(self):
        with pytest.raises(ValidationError, match="filter_expression not allowed"):
            PolicyCreate(
                name="bad",
                policy_type="masking",
                masking_columns=["ssn"],
                masking_function="redact",
                filter_expression="x = 1",
            )


# ===========================================================================
# PolicyUpdate
# ===========================================================================


class TestPolicyUpdate:
    def test_all_none_by_default(self):
        pu = PolicyUpdate()
        assert pu.name is None
        assert pu.priority is None
        assert pu.is_enabled is None

    def test_partial_update(self):
        pu = PolicyUpdate(name="renamed", priority=5)
        assert pu.name == "renamed"
        assert pu.priority == 5
        assert pu.effect is None

    def test_exclude_none_in_dump(self):
        pu = PolicyUpdate(name="renamed")
        d = pu.model_dump(exclude_none=True)
        assert d == {"name": "renamed"}

    def test_name_min_length(self):
        with pytest.raises(ValidationError):
            PolicyUpdate(name="")

    def test_name_max_length(self):
        with pytest.raises(ValidationError):
            PolicyUpdate(name="x" * 256)

    def test_all_fields_set(self):
        pu = PolicyUpdate(
            name="updated",
            description="desc",
            catalog_pattern="sales",
            namespace_pattern="crm",
            table_pattern="users",
            effect="allow",
            priority=10,
            is_enabled=False,
            group_ids=["g-1"],
            user_ids=["u-1"],
            masking_columns=["email"],
            masking_function="hash",
            masking_config={"hash_length": 8},
        )
        d = pu.model_dump(exclude_none=True)
        assert len(d) == 13


# ===========================================================================
# AuditEntry
# ===========================================================================


class TestAuditEntry:
    def test_minimal(self):
        e = AuditEntry(
            id=1,
            user_id="u-1",
            effect="allow",
            evaluated_at=datetime(2025, 1, 1),
        )
        assert e.policy_id is None
        assert e.policy_name is None
        assert e.user_email is None
        assert e.table_identifier is None
        assert e.reason is None
        assert e.ip_address is None

    def test_with_all_fields(self):
        e = AuditEntry(
            id=42,
            policy_id="p-1",
            policy_name="block all",
            user_id="u-1",
            user_email="test@example.com",
            table_identifier="c.n.t",
            effect="deny",
            reason="policy match",
            ip_address="10.0.0.1",
            evaluated_at=datetime(2025, 6, 15, 12, 30),
        )
        assert e.id == 42
        assert e.ip_address == "10.0.0.1"

    def test_requires_id(self):
        with pytest.raises(ValidationError):
            AuditEntry(user_id="u-1", effect="allow", evaluated_at=datetime.now())

    def test_requires_evaluated_at(self):
        with pytest.raises(ValidationError):
            AuditEntry(id=1, user_id="u-1", effect="allow")

    def test_parses_iso_datetime_string(self):
        e = AuditEntry(
            id=1,
            user_id="u-1",
            effect="allow",
            evaluated_at="2025-03-15T08:30:00",
        )
        assert e.evaluated_at == datetime(2025, 3, 15, 8, 30)


# ===========================================================================
# AuditLogResponse
# ===========================================================================


class TestAuditLogResponse:
    def test_with_entries(self):
        resp = AuditLogResponse(
            entries=[
                AuditEntry(
                    id=1,
                    user_id="u-1",
                    effect="allow",
                    evaluated_at=datetime(2025, 1, 1),
                )
            ],
            total=1,
            limit=100,
            offset=0,
        )
        assert len(resp.entries) == 1
        assert resp.total == 1

    def test_empty_entries(self):
        resp = AuditLogResponse(entries=[], total=0, limit=100, offset=0)
        assert resp.entries == []

    def test_requires_all_pagination_fields(self):
        with pytest.raises(ValidationError):
            AuditLogResponse(entries=[], total=0, limit=100)

    def test_pagination_values(self):
        resp = AuditLogResponse(entries=[], total=500, limit=20, offset=40)
        assert resp.total == 500
        assert resp.limit == 20
        assert resp.offset == 40
