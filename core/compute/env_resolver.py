"""Hierarchical env-var resolver — precedence + ``enabled`` filter.

The SAME resolver powers two callers (WS spec 2e20b90c):
  * ``GET /api/v1/env/effective`` — with masked secret values + a
    name-only system tier; and
  * spin-up injection — with real values, over the admin tiers only (the
    system tier is layered structurally at the pod level via explicit
    ``env`` beating ``envFrom``, so it is not fed in here).

Precedence, top wins: ``system`` > ``project`` > ``workspace`` > ``platform``.

Semantics:
  * ``enabled=False`` rows drop out of resolution entirely (an inherited
    value shows through).
  * empty string is a REAL value (``KEY=`` injected), not an unset.
  * no downward tombstones — a lower level can shadow an inherited var but
    cannot remove it.

Pure functions, immutable dataclasses: :func:`resolve` never mutates its
input and always returns fresh objects.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

# Precedence rank — higher wins.
_TIER_RANK: dict[str, int] = {
    "platform": 1,
    "workspace": 2,
    "project": 3,
    "system": 4,
}


@dataclass(frozen=True)
class ResolvedEntry:
    """One candidate entry fed into the resolver.

    ``value`` carries the real value (injection) or a masked/None value
    (effective view). ``type`` is ``plain`` | ``secret`` | ``system``.
    """

    tier: str
    scope_ref: Optional[str]
    key: str
    type: str
    value: Optional[str]
    enabled: bool = True


@dataclass(frozen=True)
class MergedSource:
    """Provenance of a winning value or a shadowed origin."""

    tier: str
    scope_ref: Optional[str]


@dataclass(frozen=True)
class MergedEnvEntry:
    """The winning value for one key plus what it overrode."""

    key: str
    type: str
    value: Optional[str]
    source: MergedSource
    shadows: tuple[MergedSource, ...] = field(default_factory=tuple)


def resolve(entries: "list[ResolvedEntry]") -> "list[MergedEnvEntry]":
    """Flatten precedence and drop disabled rows.

    Returns one :class:`MergedEnvEntry` per surviving key, sorted by key for
    deterministic output. Input is never mutated.
    """
    # 1) drop disabled rows — an inherited value shows through.
    active = [e for e in entries if e.enabled]

    # 2) group by key.
    by_key: dict[str, list[ResolvedEntry]] = {}
    for entry in active:
        by_key.setdefault(entry.key, []).append(entry)

    # 3) within each key, highest tier wins; the rest become shadows.
    merged: list[MergedEnvEntry] = []
    for key, group in by_key.items():
        # Sort ascending by rank; a stable sort keeps input order for any
        # (shouldn't-happen) same-tier collision, so output is deterministic.
        ordered = sorted(group, key=lambda e: _TIER_RANK.get(e.tier, 0))
        winner = ordered[-1]
        shadows = tuple(
            MergedSource(tier=e.tier, scope_ref=e.scope_ref)
            for e in ordered[:-1]
        )
        merged.append(
            MergedEnvEntry(
                key=key,
                type=winner.type,
                value=winner.value,
                source=MergedSource(tier=winner.tier, scope_ref=winner.scope_ref),
                shadows=shadows,
            )
        )

    return sorted(merged, key=lambda m: m.key)


def to_env_maps(
    merged: "list[MergedEnvEntry]",
) -> "tuple[dict[str, str], dict[str, str]]":
    """Split resolved admin winners into (plain, secret) env maps for
    injection. Empty-string values are preserved (a real ``KEY=``). Entries
    with a ``None`` value (e.g. a name-only system tier) are skipped.
    """
    plain: dict[str, str] = {}
    secret: dict[str, str] = {}
    for m in merged:
        if m.value is None:
            continue
        if m.type == "secret":
            secret[m.key] = m.value
        else:
            plain[m.key] = m.value
    return plain, secret
