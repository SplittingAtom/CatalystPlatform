# Catalyst Perf — Run Ledger
Updated: (cold start) @ Cycle 0 / setup

## NEXT ACTION
Probe environment (platform reachable? tools: k6/hey, duckdb, lighthouse, py-spy present?), then scaffold `scripts/bench-lake/` harness skeleton and begin Cycle 0 Workstream E dataset planning within the disk budget.

## Frozen contract
docs/perf-lake/contract.md — NOT YET WRITTEN (frozen at end of Cycle 0).

## Baseline
docs/perf-lake/baseline.md — NOT YET WRITTEN (Cycle 0 output).

## Footprint budget (recorded at cold start, sha TBD)
- Local disk free: **39 GiB** (/System/Volumes/Data, 91% used). 50% = ~19.5 GiB.
- **Benchmark data cap = min(19.5 GiB local, 250 GB) = ~19.5 GiB.** MinIO object store capacity (192.168.1.5) = TBD (probe in Cycle 0). Scale ALL datasets down to fit; never skip a workstream.

## Datasets loaded (verify each on restart)
| dataset | rows | on-disk | namespace.table | layout | loaded @ sha |
| (none yet) | | | | | |

## Cycle log
- Cycle 0 baseline: IN PROGRESS — setup done, workstreams A–E NOT STARTED
- Cycles 1–5: NOT STARTED
- Phase C (Foundry data apps): NOT STARTED

## Delta table (vs frozen baseline)
| metric | baseline | c1 | c2 | c3 | c4 | c5 | verdict |
| (none yet) | | | | | | | |

## Open tickets
- (none yet)

## Decisions taken unattended
- Branch `perf/lake-cycle-0` created off `main` (not off demos/soak). Prior Foundry run's `docs/perf/` + branches `perf/cycle-0..3` left untouched per §3. This run lives in `docs/perf-lake/` + `scripts/bench-lake/`.

## Blocked
- (none yet)

## Key facts carried across clears
- Hadron: X-API-Key auth WORKS for the catalyst key (a stale memory says otherwise — ignore it). Project `catalyst`, agent id `lake-perf`.
- PARKED — do not promote/implement: CAT-81 (cred vending v2), CAT-82..93 (query-engine hardening, spec 1bb23f4a). File own new `perf` tickets; link if overlapping.
- Existing `scripts/bench/` = prior Foundry harness. EXTEND a sibling `scripts/bench-lake/`, do not repurpose.
- Namespaces strictly two-level (`catalog.namespace`). PyIceberg pinned `>=0.11.1,<0.12`.
