"""Env-var resolver: precedence + enabled filter (WS spec 2e20b90c).

The SAME resolver powers /env/effective (masked) and spin-up injection
(real values). Precedence, top wins: system > project > workspace > platform.
"""

from core.compute.env_resolver import (
    ResolvedEntry,
    resolve,
    to_env_maps,
)


def _e(tier, key, value, *, scope_ref=None, type="plain", enabled=True):
    return ResolvedEntry(
        tier=tier,
        scope_ref=scope_ref,
        key=key,
        type=type,
        value=value,
        enabled=enabled,
    )


def test_single_workspace_var_wins_by_default():
    merged = resolve([_e("workspace", "API_HOST", "ws.example", scope_ref="acme")])
    assert len(merged) == 1
    assert merged[0].key == "API_HOST"
    assert merged[0].value == "ws.example"
    assert merged[0].source.tier == "workspace"
    assert merged[0].shadows == ()


def test_project_overrides_workspace_of_same_key():
    merged = resolve(
        [
            _e("workspace", "API_HOST", "ws.example", scope_ref="acme"),
            _e("project", "API_HOST", "proj.example", scope_ref="acme/web"),
        ]
    )
    (m,) = merged
    assert m.value == "proj.example"
    assert m.source.tier == "project"
    # the workspace value is recorded as shadowed, with its scope_ref
    assert [(s.tier, s.scope_ref) for s in m.shadows] == [("workspace", "acme")]


def test_full_precedence_platform_workspace_project():
    merged = resolve(
        [
            _e("platform", "K", "p"),
            _e("workspace", "K", "w", scope_ref="acme"),
            _e("project", "K", "x", scope_ref="acme/web"),
        ]
    )
    (m,) = merged
    assert m.value == "x" and m.source.tier == "project"
    assert {s.tier for s in m.shadows} == {"platform", "workspace"}


def test_system_wins_over_admin_of_same_key():
    merged = resolve(
        [
            _e("project", "OPENAI_API_KEY", "sneaky", scope_ref="acme/web"),
            _e("system", "OPENAI_API_KEY", None, type="system"),
        ]
    )
    (m,) = merged
    assert m.source.tier == "system"
    assert m.type == "system"
    assert [s.tier for s in m.shadows] == ["project"]


def test_disabled_row_drops_out_inherited_shows_through():
    merged = resolve(
        [
            _e("platform", "K", "platform-val"),
            _e("workspace", "K", "ws-val", scope_ref="acme", enabled=False),
        ]
    )
    (m,) = merged
    # the disabled workspace row is gone; platform value shows through
    assert m.value == "platform-val"
    assert m.source.tier == "platform"
    assert m.shadows == ()


def test_empty_string_is_a_real_value_not_unset():
    merged = resolve(
        [
            _e("platform", "K", "platform-val"),
            _e("workspace", "K", "", scope_ref="acme"),
        ]
    )
    (m,) = merged
    # workspace shadows platform with an explicit empty string
    assert m.value == ""
    assert m.source.tier == "workspace"
    assert [s.tier for s in m.shadows] == ["platform"]


def test_independent_keys_all_survive():
    merged = resolve(
        [
            _e("platform", "A", "1"),
            _e("workspace", "B", "2", scope_ref="acme"),
        ]
    )
    assert {m.key: m.value for m in merged} == {"A": "1", "B": "2"}


def test_output_is_deterministically_sorted_by_key():
    merged = resolve(
        [
            _e("platform", "Z", "1"),
            _e("platform", "A", "2"),
            _e("platform", "M", "3"),
        ]
    )
    assert [m.key for m in merged] == ["A", "M", "Z"]


def test_to_env_maps_splits_plain_and_secret():
    merged = resolve(
        [
            _e("workspace", "PLAIN_K", "v1", scope_ref="acme"),
            _e("project", "SECRET_K", "s1", scope_ref="acme/web", type="secret"),
        ]
    )
    plain, secret = to_env_maps(merged)
    assert plain == {"PLAIN_K": "v1"}
    assert secret == {"SECRET_K": "s1"}


def test_to_env_maps_includes_empty_string_values():
    merged = resolve([_e("platform", "EMPTY", "")])
    plain, secret = to_env_maps(merged)
    assert plain == {"EMPTY": ""}
    assert secret == {}


def test_resolve_returns_new_objects_does_not_mutate_input():
    entries = [_e("platform", "K", "v")]
    before = entries[0]
    resolve(entries)
    assert entries == [before]  # input untouched (immutable pattern)
