"""Manual compaction logic for Fusion Tables.

Reads all data from the DuckDB hot tier and appends it to the
underlying Iceberg table via PyIceberg, then clears the hot tier.
"""

import logging
import time
from datetime import datetime, timedelta, timezone

from core.fusion_hot_tier import FusionHotTier
from core.fusion_repository import FusionRepository
from core.ingestion import write_dataframe
from models.fusion import (
    CompactionResult,
    CompactionStatus,
    FusionTable,
)

logger = logging.getLogger(__name__)


def compact_fusion_table(
    fusion_table: FusionTable,
    catalog,
    repository: FusionRepository,
    force: bool = False,
) -> CompactionResult:
    """Compact the hot tier of a Fusion Table into Iceberg/Parquet.

    Args:
        fusion_table: The Fusion Table metadata.
        catalog: The Iceberg catalog instance (core.catalog.Catalog).
        repository: The FusionRepository for DB updates.
        force: If True, skip threshold checks.

    Returns:
        CompactionResult with details of the operation.
    """
    if not force:
        should_compact = _check_thresholds(fusion_table)
        if not should_compact:
            return CompactionResult(
                rows_compacted=0,
                parquet_bytes=0,
                duration_ms=0,
                status=CompactionStatus.COMPLETED,
            )

    compaction_id = repository.record_compaction_start(fusion_table.id)
    start_time = time.monotonic()

    try:
        hot_tier = FusionHotTier(fusion_table.hot_tier_path)
        arrow_table = hot_tier.read_all_as_arrow()

        if arrow_table.num_rows == 0:
            duration_ms = int((time.monotonic() - start_time) * 1000)
            repository.record_compaction_end(
                compaction_id,
                status=CompactionStatus.COMPLETED,
                rows_compacted=0,
                duration_ms=duration_ms,
            )
            return CompactionResult(
                rows_compacted=0,
                parquet_bytes=0,
                duration_ms=duration_ms,
                status=CompactionStatus.COMPLETED,
            )

        table_identifier = f"{fusion_table.catalog_name}.{fusion_table.namespace}.{fusion_table.table_name}"
        write_dataframe(
            catalog,
            table_identifier,
            arrow_table,
            "append",
            source_type="fusion_compaction",
        )

        hot_tier.delete_all_rows()
        repository.reset_hot_metrics(fusion_table.id)

        duration_ms = int((time.monotonic() - start_time) * 1000)

        # Estimate parquet bytes from arrow table size
        parquet_bytes = arrow_table.nbytes

        repository.record_compaction_end(
            compaction_id,
            status=CompactionStatus.COMPLETED,
            rows_compacted=arrow_table.num_rows,
            parquet_bytes=parquet_bytes,
            duration_ms=duration_ms,
        )

        logger.info(
            f"Compacted {arrow_table.num_rows} rows for {table_identifier} "
            f"in {duration_ms}ms"
        )

        return CompactionResult(
            rows_compacted=arrow_table.num_rows,
            parquet_bytes=parquet_bytes,
            duration_ms=duration_ms,
            status=CompactionStatus.COMPLETED,
        )

    except Exception as e:
        duration_ms = int((time.monotonic() - start_time) * 1000)
        error_msg = str(e)
        logger.error(f"Compaction failed for {fusion_table.id}: {error_msg}")

        # Write-stage failures are already published at the write_dataframe()
        # choke point; this covers hot-tier read failures before the write.
        if not getattr(e, "_ingestion_event_published", False):
            try:
                from core import event_types
                from core.event_publishers import publish_ingestion_event

                publish_ingestion_event(
                    event_types.INGESTION_FAILED,
                    f"{fusion_table.catalog_name}.{fusion_table.namespace}."
                    f"{fusion_table.table_name}",
                    source_type="fusion_compaction",
                    error=error_msg,
                    duration_ms=duration_ms,
                )
            except Exception as event_exc:
                logger.warning(
                    "Failed to publish compaction failure event: %s", event_exc
                )

        repository.record_compaction_end(
            compaction_id,
            status=CompactionStatus.FAILED,
            duration_ms=duration_ms,
            error_message=error_msg[:2000],
        )

        return CompactionResult(
            rows_compacted=0,
            parquet_bytes=0,
            duration_ms=duration_ms,
            status=CompactionStatus.FAILED,
        )


def compact_all_due(catalog, repository: FusionRepository) -> dict:
    """Scan all fusion tables and compact any that meet thresholds.

    Args:
        catalog: The Iceberg catalog instance.
        repository: The FusionRepository for DB operations.

    Returns:
        Dict with tables_scanned, tables_compacted, total_rows_compacted, errors.
    """
    due_tables = repository.list_due_for_compaction()
    logger.info(f"Fusion auto-compaction scan: {len(due_tables)} table(s) due")

    results = {
        "tables_scanned": len(due_tables),
        "tables_compacted": 0,
        "total_rows_compacted": 0,
        "errors": [],
    }
    for ft in due_tables:
        ident = f"{ft.catalog_name}.{ft.namespace}.{ft.table_name}"
        try:
            result = compact_fusion_table(ft, catalog, repository, force=True)
            if result.status == CompactionStatus.COMPLETED and result.rows_compacted > 0:
                results["tables_compacted"] += 1
                results["total_rows_compacted"] += result.rows_compacted
        except Exception as e:
            logger.error(f"Auto-compaction failed for {ident}: {e}")
            results["errors"].append({"table": ident, "error": str(e)})

    logger.info(
        f"Fusion auto-compaction complete: "
        f"{results['tables_compacted']}/{results['tables_scanned']} compacted, "
        f"{results['total_rows_compacted']} rows, "
        f"{len(results['errors'])} error(s)"
    )
    return results


def _check_thresholds(fusion_table: FusionTable) -> bool:
    """Check if compaction thresholds are met."""
    strategy = fusion_table.compaction_strategy

    row_met = fusion_table.hot_row_count >= fusion_table.row_threshold
    time_met = False

    if fusion_table.hot_oldest_timestamp:
        age = datetime.now(timezone.utc) - fusion_table.hot_oldest_timestamp.replace(tzinfo=timezone.utc)
        time_met = age >= timedelta(hours=fusion_table.time_threshold_hours)

    if strategy == "row_count":
        return row_met
    elif strategy == "time_based":
        return time_met
    else:
        # "both" — trigger if either threshold is met
        return row_met or time_met
