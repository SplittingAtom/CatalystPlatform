"""CAT-287 H1: location rules that keep one table's storage scope off another's."""

import pytest
from pyiceberg.table.update import (
    RemovePropertiesUpdate,
    SetLocationUpdate,
    SetPropertiesUpdate,
)

from core.iceberg_location_guard import (
    Footprint,
    LocationRejected,
    check_commit_updates,
    check_path_properties,
    find_overlap,
    footprints_from_rows,
    is_same_or_under,
    locations_overlap,
    normalize_location,
    reject_warehouse_root,
    require_canonical,
)

ROOT = "s3://catalyst/warehouse"
LOC = f"{ROOT}/sales.raw/orders"


class TestNormalize:
    def test_strips_trailing_slashes_and_whitespace(self):
        assert normalize_location(f" {LOC}// ") == LOC

    def test_s3a_and_s3n_compare_as_s3(self):
        assert normalize_location("s3a://catalyst/w/t") == "s3://catalyst/w/t"
        assert normalize_location("S3N://catalyst/w/t") == "s3://catalyst/w/t"

    @pytest.mark.parametrize("bad", ["", "   ", None, "s3://b/w/../x", "s3://b/w//x"])
    def test_rejects_empty_or_relative(self, bad):
        with pytest.raises(LocationRejected):
            normalize_location(bad)


class TestOverlap:
    def test_same_or_under_at_slash_boundary(self):
        assert is_same_or_under(LOC, LOC)
        assert is_same_or_under(f"{LOC}/data", LOC)
        assert not is_same_or_under(f"{LOC}_other", LOC)

    def test_overlap_is_symmetric(self):
        assert locations_overlap(LOC, f"{LOC}/x")
        assert locations_overlap(f"{LOC}/x", LOC)
        assert locations_overlap(ROOT, LOC)
        assert not locations_overlap(LOC, f"{ROOT}/sales.raw/orders2")

    def test_different_buckets_never_overlap(self):
        assert not locations_overlap("s3://a/w/t", "s3://b/w/t")


class TestWarehouseRoot:
    @pytest.mark.parametrize("loc", [ROOT, ROOT + "/", "s3://catalyst", "s3a://catalyst/warehouse"])
    def test_root_or_ancestor_rejected(self, loc):
        with pytest.raises(LocationRejected, match="warehouse root"):
            reject_warehouse_root(loc, ROOT)

    def test_table_dir_accepted(self):
        reject_warehouse_root(LOC, ROOT)

    def test_sibling_of_root_is_not_root(self):
        reject_warehouse_root("s3://catalyst/warehouse2/t", ROOT)


class TestCanonical:
    def test_canonical_and_below_accepted(self):
        require_canonical(LOC, ROOT, "sales.raw", "orders")
        require_canonical(f"{LOC}/v2", ROOT, "sales.raw", "orders")

    @pytest.mark.parametrize("loc", [
        f"{ROOT}/sales.raw/other",
        f"{ROOT}/custom/path",
        f"{ROOT}/sales.raw/orders_evil",
        ROOT,
    ])
    def test_elsewhere_rejected(self, loc):
        with pytest.raises(LocationRejected, match="must be under"):
            require_canonical(loc, ROOT, "sales.raw", "orders")


class TestFootprints:
    def test_standard_layout_uses_table_dir(self):
        rows = [("sales.raw.orders", f"{LOC}/metadata/00001-x.metadata.json")]
        footprints, unknown = footprints_from_rows(rows)
        assert footprints == (Footprint("sales.raw.orders", LOC),)
        assert unknown == ()

    def test_out_of_layout_metadata_is_reported_and_kept(self):
        meta = "s3://catalyst/elsewhere/meta/v1.metadata.json"
        footprints, unknown = footprints_from_rows([("a.b.t", meta)])
        assert footprints == (Footprint("a.b.t", "s3://catalyst/elsewhere/meta"),)
        assert unknown == ("a.b.t",)

    def test_rows_without_metadata_skipped(self):
        assert footprints_from_rows([("a.b.t", None), ("a.b.u", "")]) == ((), ())


class TestFindOverlap:
    FOOTPRINTS = (Footprint("sales.raw.orders", LOC), Footprint("mlb.x.t", f"{ROOT}/mlb.x/t"))

    @pytest.mark.parametrize("loc", [LOC, f"{LOC}/inner", ROOT, f"{ROOT}/sales.raw"])
    def test_any_overlap_found(self, loc):
        assert find_overlap(loc, self.FOOTPRINTS) == "sales.raw.orders"

    def test_disjoint_location_passes(self):
        assert find_overlap(f"{ROOT}/sales.raw/orders2", self.FOOTPRINTS) is None

    def test_excluded_identifier_ignored(self):
        assert find_overlap(LOC, self.FOOTPRINTS, exclude="sales.raw.orders") is None


class TestCommitUpdates:
    def test_set_location_change_rejected(self):
        with pytest.raises(LocationRejected, match="set-location"):
            check_commit_updates([SetLocationUpdate(location=f"{ROOT}/sales.raw/x")], LOC)

    def test_set_location_to_other_bucket_rejected(self):
        with pytest.raises(LocationRejected):
            check_commit_updates([SetLocationUpdate(location="s3://catalystsilver/w/t")], LOC)

    def test_set_location_noop_allowed(self):
        check_commit_updates([SetLocationUpdate(location=LOC + "/")], LOC)

    @pytest.mark.parametrize("key", [
        "write.data.path", "write.metadata.path",
        "write.object-storage.path", "write.folder-storage.path"])
    def test_path_property_outside_location_rejected(self, key):
        with pytest.raises(LocationRejected, match=key):
            check_commit_updates(
                [SetPropertiesUpdate(updates={key: f"{ROOT}/sales.raw/victim/data"})], LOC)

    def test_path_property_inside_location_allowed(self):
        check_commit_updates([SetPropertiesUpdate(updates={"write.data.path": f"{LOC}/data2"})], LOC)

    def test_unrelated_updates_allowed(self):
        check_commit_updates([
            SetPropertiesUpdate(updates={"owner": "x"}),
            RemovePropertiesUpdate(removals=["write.data.path"]),
        ], LOC)


class TestPathProperties:
    def test_create_properties_checked(self):
        with pytest.raises(LocationRejected):
            check_path_properties({"write.metadata.path": "s3://catalyst/other"}, LOC)

    def test_empty_ok(self):
        check_path_properties({}, LOC)
        check_path_properties(None, LOC)
