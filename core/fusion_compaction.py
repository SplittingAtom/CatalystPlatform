"""Manual compaction logic for Fusion Tables.

Reads all data from the DuckDB hot tier and appends it to the
underlying Iceberg table via PyIceberg, then clears the hot tier.
"""

import logging
import time
from datetime import datetime, timedelta, timezone

from core.fusion_hot_tier import FusionHotTier
from core.fusion_repository import FusionRepository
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
        iceberg_table = catalog.get_table(table_identifier)
        iceberg_table.append(arrow_table)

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
