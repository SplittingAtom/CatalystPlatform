"""CAT-287: inline STS session policies scoped to one Iceberg table."""

import json

import pytest

from core.sts_session_policy import (
    AccessMode,
    S3Prefix,
    build_session_policy,
    parse_s3_prefix,
    table_scope,
)

LOC = "s3://catalyst/warehouse/mlb/batting"


class TestParse:
    def test_parses_bucket_and_prefix(self):
        assert parse_s3_prefix(LOC) == S3Prefix("catalyst", "warehouse/mlb/batting")

    def test_strips_trailing_slash(self):
        assert parse_s3_prefix(LOC + "/").prefix == "warehouse/mlb/batting"

    def test_accepts_s3a(self):
        assert parse_s3_prefix("s3a://b/x/y").bucket == "b"

    @pytest.mark.parametrize("bad", [
        "", "   ", None, "s3://catalyst", "s3://catalyst/", "file:///tmp/x",
        "http://catalyst/x", "s3:///x", "s3://catalyst/a/../../other",
        "s3://catalyst/warehouse/*", "s3://catalyst/ware?house", "s3://cat*/x",
        "s3://catalyst/a/${aws:username}",
    ])
    def test_rejects_widening_or_malformed(self, bad):
        with pytest.raises(ValueError):
            parse_s3_prefix(bad)


class TestScope:
    def test_metadata_under_location_adds_nothing(self):
        scope = table_scope(LOC, LOC + "/metadata/00001-x.metadata.json")
        assert scope.extra_read == ()

    def test_metadata_elsewhere_added_read_only(self):
        scope = table_scope(LOC, "s3://catalyst/registered/meta/v1.metadata.json")
        assert scope.extra_read == (S3Prefix("catalyst", "registered/meta"),)

    def test_sibling_prefix_is_not_under_location(self):
        scope = table_scope(LOC, "s3://catalyst/warehouse/mlb/batting_v2/metadata/v1.json")
        assert scope.extra_read == (S3Prefix("catalyst", "warehouse/mlb/batting_v2/metadata"),)

    def test_metadata_at_bucket_root_rejected(self):
        with pytest.raises(ValueError):
            table_scope(LOC, "s3://catalyst/v1.metadata.json")


def _actions(policy):
    return {a for st in policy["Statement"] for a in st["Action"]}


class TestPolicy:
    def test_read_policy_shape(self):
        policy = build_session_policy(table_scope(LOC), AccessMode.READ)
        assert policy["Version"] == "2012-10-17"
        assert _actions(policy) == {"s3:GetObject", "s3:ListBucket"}
        get = policy["Statement"][0]
        assert get["Resource"] == ["arn:aws:s3:::catalyst/warehouse/mlb/batting/*"]
        lst = policy["Statement"][1]
        assert lst["Resource"] == ["arn:aws:s3:::catalyst"]
        assert lst["Condition"] == {"StringLike": {"s3:prefix": [
            "warehouse/mlb/batting/", "warehouse/mlb/batting/*"]}}

    def test_list_prefix_never_matches_sibling_tables(self):
        """L1: the bare prefix (no slash) would list ``batting_other/`` keys."""
        policy = build_session_policy(table_scope(LOC), AccessMode.READ)
        values = policy["Statement"][1]["Condition"]["StringLike"]["s3:prefix"]
        assert "warehouse/mlb/batting" not in values
        assert all(v.startswith("warehouse/mlb/batting/") for v in values)

    def test_read_policy_never_writes(self):
        policy = build_session_policy(table_scope(LOC), AccessMode.READ)
        assert not {"s3:PutObject", "s3:DeleteObject"} & _actions(policy)

    def test_write_policy_adds_put_delete_on_location_only(self):
        scope = table_scope(LOC, "s3://catalyst/registered/meta/v1.metadata.json")
        policy = build_session_policy(scope, AccessMode.WRITE)
        writes = [st for st in policy["Statement"] if "s3:PutObject" in st["Action"]]
        assert len(writes) == 1
        assert writes[0]["Resource"] == ["arn:aws:s3:::catalyst/warehouse/mlb/batting/*"]
        assert "s3:DeleteObject" in writes[0]["Action"]

    def test_no_unscoped_bucket_statement(self):
        policy = build_session_policy(table_scope(LOC), AccessMode.WRITE)
        for st in policy["Statement"]:
            for res in st["Resource"]:
                if res == "arn:aws:s3:::catalyst":
                    assert "Condition" in st, st

    def test_extra_read_prefix_in_get_and_list(self):
        scope = table_scope(LOC, "s3://catalyst/registered/meta/v1.metadata.json")
        policy = build_session_policy(scope, AccessMode.READ)
        assert "arn:aws:s3:::catalyst/registered/meta/*" in policy["Statement"][0]["Resource"]
        assert "registered/meta/*" in policy["Statement"][1]["Condition"]["StringLike"]["s3:prefix"]

    def test_policy_is_json_serialisable_and_small(self):
        policy = build_session_policy(table_scope(LOC), AccessMode.WRITE)
        # MinIO / AWS cap packed session policies at 2048 bytes.
        assert len(json.dumps(policy, separators=(",", ":"))) < 2048
