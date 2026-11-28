"""Training-dataset build orchestration (CAT-140, spec sections
"Training Dataset" / "Point-in-Time Join" / D5/D6).

Composes the P2 primitives into the full build:

    registry row → view specs → generated PIT SQL (CAT-138)
    → snapshot pins (CAT-139) → pinned DuckDB registration
    → spine validation (D2) → deadline/cancel-guarded execution (CAT-137)
    → Iceberg output table (D5, the only build target)
    → status/row_count/build_report bookkeeping + Event Hub events.

The build runs synchronously inside a scheduler worker (or an API-side
fallback thread). Cancellation crosses processes through the dataset row:
the API sets status='cancelling'; a watchdog thread here polls the row and
fires CancellableQueryRun.cancel(), which interrupts DuckDB.

Regenerate re-executes the *stored* generated SQL against the *stored*
pins — byte-identical output even if feature views were edited or source
tables written since the original build.
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, timezone
from typing import Any, Optional

from core import event_types
from core.event_publishers import publish_feature_event
from core.sql_guard import lock_down, require_single_statement
from core.feature_build_runner import (
    BuildCancelledError,
    BuildTimeoutError,
    CancellableQueryRun,
    get_build_run_registry,
)
from core.feature_pit_sql import (
    GeneratedPIT,
    ViewJoinSpec,
    generate_pit_sql,
    validate_spine,
)
from core.data_policies.enforcement import PolicyResolver
from core.feature_snapshot_pins import (
    PinExpiredError,
    register_pinned_tables,
    resolve_pins,
)

logger = logging.getLogger(__name__)

DEFAULT_BUILD_TIMEOUT_SECONDS = int(os.getenv("FEATURE_BUILD_TIMEOUT_SECONDS", "1800"))
PREVIEW_TIMEOUT_SECONDS = int(os.getenv("FEATURE_PREVIEW_TIMEOUT_SECONDS", "120"))
PREVIEW_MAX_ROWS = 500
_CANCEL_POLL_SECONDS = 2.0


class DatasetBuildError(Exception):
    """A build failed for a reason the user must see (validation, output
    conflicts, expired pins)."""


def build_view_specs(
    repo: Any, refs: list[dict[str, Any]]
) -> tuple[list[ViewJoinSpec], list[dict[str, Any]]]:
    """Resolve dataset view refs against the registry.

    Accepts both the API shape ``{"view": name, "columns": [...]}`` and the
    stored shape ``{"view_id":…, "view_name":…, "columns":…}``. Returns the
    join specs plus the normalized stored refs.
    """
    specs: list[ViewJoinSpec] = []
    normalized: list[dict[str, Any]] = []
    for ref in refs:
        view_name = ref.get("view") or ref.get("view_name")
        if not view_name:
            raise DatasetBuildError(f"feature view ref missing a view name: {ref}")
        row = repo.get_view(view_name)
        if row is None:
            raise DatasetBuildError(f"feature view '{view_name}' does not exist")
        view_columns = [c["name"] for c in row["feature_columns"]]
        columns = ref.get("columns") or view_columns
        unknown = [c for c in columns if c not in view_columns]
        if unknown:
            raise DatasetBuildError(
                f"columns {unknown} are not feature columns of view '{view_name}'"
            )
        specs.append(
            ViewJoinSpec(
                view_name=view_name,
                table_identifier=f"{row['table_namespace']}.{row['table_name']}",
                key_columns=row["key_columns"],
                event_time_column=row["event_time_column"],
                columns=columns,
                ttl_seconds=row["ttl_seconds"],
            )
        )
        normalized.append(
            {"view_id": str(row["id"]), "view_name": view_name, "columns": columns}
        )
    return specs, normalized


def required_spine_keys(specs: list[ViewJoinSpec]) -> list[str]:
    """Union of every view's entity key columns, first-seen order."""
    keys: list[str] = []
    for spec in specs:
        for key in spec.key_columns:
            if key not in keys:
                keys.append(key)
    return keys


def _spine_body(spine: dict[str, Any]) -> str:
    if spine.get("type") == "table":
        return f"SELECT * FROM {spine['identifier']}"
    return (spine.get("sql") or "").strip().rstrip(";")


def _sql_spine_tables(catalog: Any, spine_sql: str) -> list[str]:
    """Resolve catalog tables referenced by a SQL spine (mirrors the query
    engine's reference extraction)."""
    from core.query import _extract_table_references

    available: set[str] = set()
    for namespace in catalog.list_namespaces():
        for table_name in catalog.list_tables(namespace):
            available.add(f"{namespace}.{table_name}".lower())
    return sorted(_extract_table_references(spine_sql, available))


def referenced_tables(catalog: Any, spine: dict[str, Any], gen: GeneratedPIT) -> list[str]:
    """Every source table the build reads — feature tables + spine tables."""
    tables = list(gen.referenced_tables)
    if spine.get("type") == "sql":
        for identifier in _sql_spine_tables(catalog, spine["sql"]):
            if identifier not in tables:
                tables.append(identifier)
    return tables


def selected_columns_map(
    spine: dict[str, Any],
    specs: list[ViewJoinSpec],
    spine_tables: Optional[list[str]] = None,
) -> dict[str, list[str]]:
    """Column pruning per source table: a feature table only needs its keys,
    event time, and selected features. Spine tables load ALL columns —
    whether the spine is a table ref or SQL referencing arbitrary columns of
    a table that also backs a view (CAT-148: pruning such a table starved
    the spine of its non-feature columns and broke the build)."""
    selected: dict[str, list[str]] = {}
    for spec in specs:
        columns = selected.setdefault(spec.table_identifier, [])
        for name in [*spec.key_columns, spec.event_time_column, *spec.columns]:
            if name not in columns:
                columns.append(name)
    if spine.get("type") == "table":
        selected.pop(spine["identifier"], None)
    for identifier in spine_tables or []:
        selected.pop(identifier, None)
    return selected


def _configured_connection() -> Any:
    import duckdb

    from config.settings import get_duckdb_config

    config = get_duckdb_config()
    con = duckdb.connect()
    con.execute(f"SET memory_limit='{config.memory_limit}'")
    if config.threads > 0:
        con.execute(f"SET threads={config.threads}")
    con.execute(f"SET temp_directory='{config.temp_directory}'")
    return con


def _policy_bound_connection(
    catalog: Any,
    spine: dict[str, Any],
    pins: dict[str, Optional[int]],
    selected: dict[str, Any],
    policy_resolver: Optional[PolicyResolver],
) -> Any:
    """A sandboxed connection holding the pinned tables with Shield applied.

    The caller-written spine SQL must be one statement (CAT-215); denied
    tables raise PermissionError before anything is scanned.
    """
    if spine.get("type") == "sql":
        require_single_statement(spine["sql"])
    policies = (
        policy_resolver(frozenset(t.lower() for t in pins))
        if policy_resolver is not None and pins else {}
    )
    con = _configured_connection()
    try:
        register_pinned_tables(con, catalog, pins, selected_columns=selected, policies=policies)
        lock_down(con)  # CAT-215: spine SQL is caller-written
        return con
    except Exception:
        con.close()
        raise


class _CancelWatchdog:
    """Polls the dataset row for status='cancelling' and fires run.cancel()."""

    def __init__(self, repo: Any, dataset_id: str, run: CancellableQueryRun):
        self._repo = repo
        self._dataset_id = dataset_id
        self._run = run
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._poll, daemon=True, name=f"cancel-watch-{dataset_id[:8]}"
        )
        self._thread.start()

    def _poll(self) -> None:
        while not self._stop.wait(_CANCEL_POLL_SECONDS):
            try:
                if self._repo.get_dataset_status(self._dataset_id) == "cancelling":
                    logger.info("Cancel requested for dataset %s", self._dataset_id)
                    self._run.cancel()
                    return
            except Exception as e:
                logger.warning("Cancel watchdog poll failed: %s", e)

    def stop(self) -> None:
        self._stop.set()


def _emit(event_type: str, row: dict[str, Any], data: dict[str, Any]) -> None:
    output = row.get("output") or {}
    publish_feature_event(
        event_type=event_type,
        subject_type="training_dataset",
        subject_identifier=row["name"],
        user_id="system",
        user_email=row.get("created_by") or "system",
        subject_namespace=output.get("namespace", ""),
        data={"dataset_id": str(row["id"]), **data},
    )


def _fail(repo: Any, row: dict[str, Any], status: str, error: str) -> None:
    repo.update_dataset(
        str(row["id"]),
        {
            "status": status,
            "error_message": error,
            "completed_at": datetime.now(timezone.utc),
        },
    )
    _emit(
        event_types.FEATURE_DATASET_BUILD_FAILED,
        row,
        {"error": error, "status": status},
    )


def execute_build(
    dataset_id: str,
    catalog: Any,
    repo: Any,
    timeout_seconds: Optional[float] = None,
    regenerate: bool = False,
    policy_resolver: Optional[PolicyResolver] = None,
) -> dict[str, Any]:
    """Run one dataset build end-to-end; returns an output summary.

    ``policy_resolver`` evaluates Shield as the dataset OWNER (resolved at
    run time by the caller); its row filters and masks are applied to every
    pinned table, so the output table holds only owner-visible data (H3).

    Never raises for build failures — the dataset row carries the honest
    status + error_message; the summary reports success=False.
    """
    row = repo.get_dataset(dataset_id)
    if row is None:
        raise DatasetBuildError(f"training dataset '{dataset_id}' not found")

    if not repo.transition_dataset_status(
        dataset_id, ["pending", "ready", "failed"], "building"
    ):
        current = repo.get_dataset_status(dataset_id)
        if current == "cancelling":
            repo.update_dataset(dataset_id, {"status": "cancelled"})
            return {"success": False, "status": "cancelled", "error": "cancelled before start"}
        raise DatasetBuildError(
            f"dataset is not in a buildable state (status={current})"
        )

    timeout = timeout_seconds or DEFAULT_BUILD_TIMEOUT_SECONDS
    _emit(
        event_types.FEATURE_DATASET_BUILD_STARTED,
        row,
        {"regenerate": regenerate, "timeout_seconds": timeout},
    )

    con = None
    watchdog = None
    registry = get_build_run_registry()
    try:
        specs, normalized_refs = build_view_specs(repo, row["feature_view_refs"])
        spine = row["spine"]
        stored_report = row.get("build_report") or {}

        if regenerate and stored_report.get("sql"):
            sql = stored_report["sql"]
            pins = {t: p for t, p in (row.get("snapshot_pins") or {}).items()}
            selected = stored_report.get("selected_columns") or {}
            gen_warnings: list[dict[str, Any]] = stored_report.get("generator_warnings", [])
        else:
            gen = generate_pit_sql(spine, specs)
            sql = gen.sql
            spine_tables = (
                _sql_spine_tables(catalog, spine["sql"])
                if spine.get("type") == "sql" else []
            )
            pins = resolve_pins(
                catalog, [*gen.referenced_tables, *spine_tables]
            )
            selected = selected_columns_map(spine, specs, spine_tables)
            gen_warnings = [w.model_dump() for w in gen.warnings]

        con = _policy_bound_connection(catalog, spine, pins, selected, policy_resolver)

        validation = validate_spine(
            con,
            spine_sql=_spine_body(spine),
            timestamp_column=spine["timestamp_column"],
            required_key_columns=required_spine_keys(specs),
        )
        if validation.errors:
            _fail(repo, row, "failed", "spine validation failed: " + "; ".join(validation.errors))
            return {"success": False, "status": "failed", "error": validation.errors}

        run = CancellableQueryRun(con, timeout_seconds=timeout)
        registry.register(dataset_id, run)
        watchdog = _CancelWatchdog(repo, dataset_id, run)

        arrow_result = run.run(lambda: con.execute(sql).fetch_arrow_table())

        output = row["output"]
        output_identifier = f"{output['namespace']}.{output['table']}"
        _land_output(catalog, output_identifier, output, arrow_result, regenerate)

        report = {
            "sql": sql,
            "selected_columns": selected,
            "generator_warnings": gen_warnings,
            "spine_warnings": [w.model_dump() for w in validation.warnings],
            "regenerate": regenerate,
        }
        repo.update_dataset(
            dataset_id,
            {
                "status": "ready",
                "row_count": arrow_result.num_rows,
                "snapshot_pins": pins,
                "build_report": report,
                "error_message": None,
                "completed_at": datetime.now(timezone.utc),
            },
        )
        _emit(
            event_types.FEATURE_DATASET_BUILD_READY,
            row,
            {
                "row_count": arrow_result.num_rows,
                "output": output_identifier,
                "pins": {t: str(p) for t, p in pins.items()},
                "regenerate": regenerate,
            },
        )
        logger.info(
            "Dataset %s built: %d rows → %s", dataset_id, arrow_result.num_rows, output_identifier
        )
        return {
            "success": True,
            "status": "ready",
            "row_count": arrow_result.num_rows,
            "output": output_identifier,
        }
    except BuildTimeoutError as e:
        _fail(repo, row, "failed", str(e))
        return {"success": False, "status": "failed", "error": str(e)}
    except BuildCancelledError:
        repo.update_dataset(
            dataset_id,
            {
                "status": "cancelled",
                "error_message": "build cancelled by user request",
                "completed_at": datetime.now(timezone.utc),
            },
        )
        _emit(event_types.FEATURE_DATASET_BUILD_FAILED, row, {"error": "cancelled", "status": "cancelled"})
        return {"success": False, "status": "cancelled", "error": "cancelled"}
    except (DatasetBuildError, PinExpiredError, ValueError, PermissionError) as e:
        _fail(repo, row, "failed", str(e))
        return {"success": False, "status": "failed", "error": str(e)}
    except Exception as e:  # honest failed status for anything unexpected
        logger.exception("Dataset build %s crashed", dataset_id)
        _fail(repo, row, "failed", f"build error: {e}")
        return {"success": False, "status": "failed", "error": str(e)}
    finally:
        registry.unregister(dataset_id)
        if watchdog is not None:
            watchdog.stop()
        if con is not None:
            con.close()


def _land_output(
    catalog: Any,
    output_identifier: str,
    output: dict[str, Any],
    arrow_result: Any,
    regenerate: bool,
) -> None:
    """Land the result as an Iceberg table (D5 — the only build target)."""
    from core.ingestion import ingest_dataframe

    exists = catalog.table_exists(output_identifier)
    if exists and not regenerate:
        raise DatasetBuildError(
            f"output table '{output_identifier}' already exists — pick a new "
            "table name (regenerate overwrites only its own output)"
        )
    if not exists:
        catalog.create_table_from_arrow(
            namespace=output["namespace"],
            table_name=output["table"],
            arrow_schema=arrow_result.schema,
        )
    ingest_dataframe(
        catalog,
        output_identifier,
        arrow_result,
        "overwrite" if (exists and regenerate) else "append",
    )


def preview_dataset(
    catalog: Any,
    repo: Any,
    spine: dict[str, Any],
    refs: list[dict[str, Any]],
    limit: int,
    policy_resolver: Optional[PolicyResolver] = None,
) -> dict[str, Any]:
    """Leakage-safe wizard preview: the same generated SQL, hard row cap.

    ``policy_resolver`` is the requesting user's: their Shield denials, row
    filters and masks apply to every source table (H3).

    Raises DatasetBuildError with the validation errors when the spine has
    correctness breakers; returns columnar rows + loud warnings otherwise.
    """
    limit = max(1, min(int(limit), PREVIEW_MAX_ROWS))
    specs, _ = build_view_specs(repo, refs)
    gen = generate_pit_sql(spine, specs)
    spine_tables = (
        _sql_spine_tables(catalog, spine["sql"]) if spine.get("type") == "sql" else []
    )
    pins = resolve_pins(catalog, [*gen.referenced_tables, *spine_tables])

    con = _policy_bound_connection(
        catalog, spine, pins, selected_columns_map(spine, specs, spine_tables), policy_resolver,
    )
    try:
        validation = validate_spine(
            con,
            spine_sql=_spine_body(spine),
            timestamp_column=spine["timestamp_column"],
            required_key_columns=required_spine_keys(specs),
        )
        if validation.errors:
            raise DatasetBuildError("; ".join(validation.errors))

        run = CancellableQueryRun(con, timeout_seconds=PREVIEW_TIMEOUT_SECONDS)
        preview_sql = f"SELECT * FROM (\n{gen.sql}\n) LIMIT {limit}"
        arrow_result = run.run(lambda: con.execute(preview_sql).fetch_arrow_table())

        warnings = list(gen.warnings) + list(validation.warnings)
        return {
            "schema": [
                {"name": f.name, "type": str(f.type)} for f in arrow_result.schema
            ],
            "data": _sanitized_columns(arrow_result),
            "row_count": arrow_result.num_rows,
            "warnings": [w.model_dump() for w in warnings],
            "generated_sql": gen.sql,
        }
    finally:
        con.close()


def _sanitized_columns(arrow_result: Any) -> dict[str, list[Any]]:
    """Arrow → JSON-safe columnar dict (NaN/Inf → None)."""
    import math

    data: dict[str, list[Any]] = {}
    for name, column in zip(arrow_result.column_names, arrow_result.columns):
        values = column.to_pylist()
        data[name] = [
            None
            if isinstance(v, float) and (math.isnan(v) or math.isinf(v))
            else v
            for v in values
        ]
    return data
