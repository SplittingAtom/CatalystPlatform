"""Neutron property projection for feature views (CAT-134).

Covers the property set, TTL omission, stale-key removal on update, and
the delete path removing exactly the projection keys and nothing else.
"""

from unittest.mock import MagicMock

from core.feature_projection import (
    PROJECTION_KEYS,
    build_projection_properties,
    clear_feature_view_projection,
    project_feature_view,
)


def _mock_table(properties):
    table = MagicMock()
    table.properties = dict(properties)
    tx = MagicMock()
    table.transaction.return_value.__enter__ = MagicMock(return_value=tx)
    table.transaction.return_value.__exit__ = MagicMock(return_value=False)
    return table, tx


def _mock_catalog(table):
    catalog = MagicMock()
    catalog.get_table.return_value = table
    return catalog


def test_build_properties_full():
    props = build_projection_properties(
        view_name="customer_behavior",
        entity_name="customer",
        key_columns=["customer_id", "merchant_id"],
        event_time_column="event_ts",
        ttl_seconds=7_776_000,
        feature_column_names=["a", "b", "c"],
    )
    assert props == {
        "catalyst.feature-view": "customer_behavior",
        "catalyst.feature-view.entity": "customer",
        "catalyst.feature-view.keys": "customer_id,merchant_id",
        "catalyst.feature-view.event-time": "event_ts",
        "catalyst.feature-view.ttl-seconds": "7776000",
        "catalyst.feature-view.features": "a,b,c",
    }


def test_build_properties_omits_ttl_when_none():
    props = build_projection_properties("v", "e", ["k"], "ts", None, ["f"])
    assert "catalyst.feature-view.ttl-seconds" not in props


def test_project_sets_properties_and_invalidates_cache():
    table, tx = _mock_table({"quality": "bronze"})
    catalog = _mock_catalog(table)
    props = build_projection_properties("v", "e", ["k"], "ts", 60, ["f"])

    project_feature_view(catalog, "nyc.taxi.trips", props)

    catalog.get_table.assert_called_once_with("nyc.taxi.trips", use_cache=False)
    tx.set_properties.assert_called_once_with(**props)
    tx.remove_properties.assert_not_called()
    catalog.invalidate_table_cache.assert_called_once_with("nyc.taxi.trips")


def test_project_removes_stale_ttl_key():
    existing = build_projection_properties("v", "e", ["k"], "ts", 60, ["f"])
    table, tx = _mock_table(existing)
    catalog = _mock_catalog(table)

    desired = build_projection_properties("v", "e", ["k"], "ts", None, ["f"])
    project_feature_view(catalog, "nyc.taxi.trips", desired)

    tx.remove_properties.assert_called_once_with("catalyst.feature-view.ttl-seconds")


def test_project_noop_when_unchanged():
    props = build_projection_properties("v", "e", ["k"], "ts", 60, ["f"])
    table, _ = _mock_table(props)
    catalog = _mock_catalog(table)

    project_feature_view(catalog, "nyc.taxi.trips", props)

    table.transaction.assert_not_called()
    catalog.invalidate_table_cache.assert_not_called()


def test_clear_removes_exactly_projection_keys():
    props = build_projection_properties("v", "e", ["k"], "ts", 60, ["f"])
    props["quality"] = "bronze"
    props["storage.bucket"] = "catalystbronze"
    table, tx = _mock_table(props)
    catalog = _mock_catalog(table)

    clear_feature_view_projection(catalog, "nyc.taxi.trips")

    removed = tx.remove_properties.call_args.args
    assert set(removed) <= set(PROJECTION_KEYS)
    assert "quality" not in removed
    assert "storage.bucket" not in removed
    assert "catalyst.feature-view" in removed
    tx.set_properties.assert_not_called()


def test_clear_noop_without_projection():
    table, _ = _mock_table({"quality": "gold"})
    catalog = _mock_catalog(table)
    clear_feature_view_projection(catalog, "nyc.taxi.trips")
    table.transaction.assert_not_called()
