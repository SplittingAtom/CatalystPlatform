"""Point-in-time join SQL generator (CAT-138, spec section "Point-in-Time Join").

Generates the correctness core of the Feature Store: one DuckDB
``ASOF LEFT JOIN`` per feature view against the spine, TTL applied as a
post-join validity mask (staler-than-TTL → NULL, never dropped rows),
multiple views composing left-to-right through CTEs. The generator is a
pure function of its inputs — identical inputs yield byte-identical SQL,
which is what makes pinned regeneration reproducible (CAT-139).

Internal columns use a ``__cat_`` prefix so user spine columns can never
collide with join plumbing; feature outputs keep their own names unless two
views expose the same column, in which case later views are disambiguated
as ``<view>__<column>`` with a loud warning.

Spine validation (D2) lives here too: hard errors for correctness breakers
(NULL spine timestamps, non-timestamp spine column, missing entity keys),
loud warnings with counts for future-dated rows.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from models.features import ValidationWarning

# DuckDB types acceptable as a spine timestamp.
_TIMESTAMP_TYPE_PREFIXES = ("TIMESTAMP", "DATE")


@dataclass(frozen=True)
class ViewJoinSpec:
    """One feature view's contribution to a PIT join."""

    view_name: str
    table_identifier: str  # dotted catalog.namespace.table
    key_columns: list[str]
    event_time_column: str
    columns: list[str]  # selected feature columns (subset of the view)
    ttl_seconds: Optional[int] = None


@dataclass(frozen=True)
class FeatureOutputColumn:
    """One feature column in the final projection."""

    name: str  # output name (disambiguated on collision)
    source_view: str
    source_column: str


@dataclass(frozen=True)
class GeneratedPIT:
    sql: str
    referenced_tables: list[str]  # spine table (when table-type) first, then views
    feature_output_columns: list[FeatureOutputColumn]
    warnings: list[ValidationWarning] = field(default_factory=list)


@dataclass(frozen=True)
class SpineValidationResult:
    errors: list[str]
    warnings: list[ValidationWarning]
    columns: list[str]


class SpineValidationError(Exception):
    """Raised by callers when SpineValidationResult.errors is non-empty."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


def _q(identifier: str) -> str:
    """Quote a column identifier for DuckDB."""
    return '"' + identifier.replace('"', '""') + '"'


def _spine_select(spine: dict[str, Any]) -> tuple[str, Optional[str]]:
    """Return (spine SELECT body, spine table identifier or None)."""
    spine_type = spine.get("type")
    if spine_type == "table":
        identifier = spine.get("identifier")
        if not identifier:
            raise ValueError("table spine requires 'identifier'")
        return f"SELECT * FROM {identifier}", identifier
    if spine_type == "sql":
        sql = (spine.get("sql") or "").strip().rstrip(";")
        if not sql:
            raise ValueError("sql spine requires 'sql'")
        return sql, None
    raise ValueError(f"unknown spine type: {spine_type!r}")


def generate_pit_sql(
    spine: dict[str, Any], views: list[ViewJoinSpec]
) -> GeneratedPIT:
    """Generate the full PIT join SQL for a spine and a list of views.

    ``spine`` is the JSONB shape stored on the training dataset:
    ``{"type": "table", "identifier": ..., "timestamp_column": ...}`` or
    ``{"type": "sql", "sql": ..., "timestamp_column": ...}``.
    """
    if not views:
        raise ValueError("at least one feature view is required")
    ts_column = spine.get("timestamp_column")
    if not ts_column:
        raise ValueError("spine requires 'timestamp_column'")

    spine_body, spine_table = _spine_select(spine)
    warnings: list[ValidationWarning] = []

    # -- assign collision-free output names -------------------------------
    output_columns: list[FeatureOutputColumn] = []
    seen_names: set[str] = set()
    for view in views:
        for col in view.columns:
            name = col if col not in seen_names else f"{view.view_name}__{col}"
            if name != col:
                warnings.append(
                    ValidationWarning(
                        code="feature_name_collision",
                        message=(
                            f"feature column '{col}' appears in more than one "
                            f"selected view; output from view '{view.view_name}' "
                            f"is renamed to '{name}'"
                        ),
                        details={"view": view.view_name, "column": col, "renamed_to": name},
                    )
                )
            seen_names.add(name)
            output_columns.append(
                FeatureOutputColumn(name=name, source_view=view.view_name, source_column=col)
            )

    # -- CTE chain: spine, then one ASOF join per view --------------------
    ctes = [f"spine AS (\n    {spine_body}\n)"]
    prev = "spine"
    internal_feature_cols: list[str] = []  # in output-column order
    marker_cols: list[str] = []
    output_iter = iter(output_columns)
    for i, view in enumerate(views):
        marker = f"__cat_ts_{i}"
        marker_cols.append(marker)
        select_parts = ["s.*"]
        for col in view.columns:
            out = next(output_iter)
            internal = f"__cat_f_{i}_{out.name}"
            internal_feature_cols.append(internal)
            select_parts.append(f"f.{_q(col)} AS {_q(internal)}")
        select_parts.append(f"f.{_q(view.event_time_column)} AS {_q(marker)}")
        on_parts = [
            f"s.{_q(key)} = f.{_q(key)}" for key in view.key_columns
        ] + [f"f.{_q(view.event_time_column)} <= s.{_q(ts_column)}"]
        ctes.append(
            f"j_{i} AS (\n"
            f"    SELECT {', '.join(select_parts)}\n"
            f"    FROM {prev} s\n"
            f"    ASOF LEFT JOIN {view.table_identifier} f\n"
            f"      ON {' AND '.join(on_parts)}\n"
            f")"
        )
        prev = f"j_{i}"

    # -- final projection: spine columns + masked/raw features ------------
    exclude = ", ".join(_q(c) for c in internal_feature_cols + marker_cols)
    projections: list[str] = []
    col_index = 0
    for i, view in enumerate(views):
        marker = _q(f"__cat_ts_{i}")
        for _ in view.columns:
            out = output_columns[col_index]
            internal = _q(internal_feature_cols[col_index])
            if view.ttl_seconds:
                projections.append(
                    f"CASE WHEN {marker} >= {_q(ts_column)} - "
                    f"INTERVAL '{int(view.ttl_seconds)} seconds' "
                    f"THEN {internal} END AS {_q(out.name)}"
                )
            else:
                projections.append(f"{internal} AS {_q(out.name)}")
            col_index += 1

    projection_sql = ",\n    ".join(projections)
    sql = (
        "WITH " + ",\n".join(ctes) + "\n"
        f"SELECT\n    * EXCLUDE ({exclude}),\n    {projection_sql}\n"
        f"FROM {prev}"
    )

    referenced = ([spine_table] if spine_table else []) + [
        v.table_identifier for v in views
    ]
    return GeneratedPIT(
        sql=sql,
        referenced_tables=referenced,
        feature_output_columns=output_columns,
        warnings=warnings,
    )


def validate_spine(
    con: Any,
    spine_sql: str,
    timestamp_column: str,
    required_key_columns: list[str],
) -> SpineValidationResult:
    """D2 spine validation against a live connection with tables registered.

    Hard errors (correctness breakers): spine SQL fails to plan, timestamp
    column missing or not a timestamp/date type, NULL timestamps (with
    count), missing entity key columns. Loud warning: future-dated rows
    (spine_ts > now()) with the row count.
    """
    body = spine_sql.strip().rstrip(";")
    try:
        described = con.execute(f"DESCRIBE SELECT * FROM ({body})").fetchall()
    except Exception as e:
        return SpineValidationResult(
            errors=[f"spine SQL is invalid: {e}"], warnings=[], columns=[]
        )

    columns = [row[0] for row in described]
    types = {row[0]: str(row[1]).upper() for row in described}

    errors: list[str] = []
    warnings: list[ValidationWarning] = []

    if timestamp_column not in types:
        errors.append(f"spine timestamp column '{timestamp_column}' does not exist")
    elif not types[timestamp_column].startswith(_TIMESTAMP_TYPE_PREFIXES):
        errors.append(
            f"spine timestamp column '{timestamp_column}' has type "
            f"'{types[timestamp_column]}' — must be a timestamp or date column"
        )

    for key in required_key_columns:
        if key not in types:
            errors.append(f"spine is missing entity key column '{key}'")

    if errors:
        return SpineValidationResult(errors=errors, warnings=warnings, columns=columns)

    ts = _q(timestamp_column)
    try:
        # fetchall, not fetchone: DuckDB 2.0 keeps an undrained result open
        # and the build's next con.sql() on this connection would then raise
        # ResourceInUseException (CAT-289).
        [(null_count, future_count)] = con.execute(
            f"SELECT count(*) FILTER (WHERE {ts} IS NULL), "
            f"count(*) FILTER (WHERE {ts} > now()) "
            f"FROM ({body})"
        ).fetchall()
    except Exception as e:
        return SpineValidationResult(
            errors=[f"spine SQL failed to execute: {e}"], warnings=[], columns=columns
        )

    if null_count:
        errors.append(
            f"spine has {null_count} row(s) with NULL '{timestamp_column}' — "
            "every spine row needs a timestamp for a point-in-time join"
        )
    if future_count:
        warnings.append(
            ValidationWarning(
                code="future_spine_rows",
                message=(
                    f"spine has {future_count} row(s) with '{timestamp_column}' "
                    "in the future — features for those rows will reflect the "
                    "latest data, not a past state"
                ),
                details={"count": int(future_count)},
            )
        )
    return SpineValidationResult(errors=errors, warnings=warnings, columns=columns)
