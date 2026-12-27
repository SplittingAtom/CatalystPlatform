"""Iceberg catalog management with multi-bucket support."""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any, Optional

import pyarrow as pa
from pyiceberg.catalog import load_catalog
from pyiceberg.catalog.sql import IcebergTables, SqlCatalog
from pyiceberg.io import load_file_io
from pyiceberg.partitioning import (
    UNPARTITIONED_PARTITION_SPEC,
    PartitionField as IcebergPartitionField,
    PartitionSpec,
)
from pyiceberg.schema import Schema
from pyiceberg.serializers import ToOutputFile
from pyiceberg.table import StagedTable, Transaction
from pyiceberg.table.locations import load_location_provider
from pyiceberg.table.metadata import new_table_metadata
from pyiceberg.table.sorting import UNSORTED_SORT_ORDER
from pyiceberg.transforms import (
    BucketTransform,
    DayTransform,
    HourTransform,
    IdentityTransform,
    MonthTransform,
    TruncateTransform,
    YearTransform,
)
from pyiceberg.types import (
    BinaryType,
    BooleanType,
    DateType,
    DoubleType,
    FloatType,
    IntegerType,
    LongType,
    NestedField,
    StringType,
    TimestampType,
)
from sqlalchemy import update
from sqlalchemy.orm import Session

from config import get_settings
from config.settings import get_app_db_uri, get_worker_config
from core.iceberg_read_cache import io_impl as iceberg_io_impl
from core.ttl_cache import KeyedTTLCache
from core.catalog_metrics import track_operation
from models import Catalog as CatalogModel, Namespace, PartitionField, PartitionTransform, Table
from models.audit import AuditStatus, CatalogOperationType, CatalogResourceType
from models.storage import BucketResolution, StorageTier

logger = logging.getLogger(__name__)


# Mapping from simple type names to Iceberg types
TYPE_MAP = {
    "string": StringType(),
    "long": LongType(),
    "int": IntegerType(),
    "integer": IntegerType(),
    "double": DoubleType(),
    "float": FloatType(),
    "boolean": BooleanType(),
    "bool": BooleanType(),
    "timestamp": TimestampType(),
    "date": DateType(),
    "binary": BinaryType(),
}

# Allowed type widenings for schema evolution
# Maps (from_type, to_type) -> resulting Iceberg type
ALLOWED_TYPE_WIDENINGS = {
    ("int", "long"): LongType(),
    ("integer", "long"): LongType(),
    ("float", "double"): DoubleType(),
}

# Mapping from Arrow types to Iceberg types
ARROW_TYPE_MAP = {
    pa.string(): "string",
    pa.large_string(): "string",
    pa.int8(): "integer",
    pa.int16(): "integer",
    pa.int32(): "integer",
    pa.int64(): "long",
    pa.uint8(): "integer",
    pa.uint16(): "integer",
    pa.uint32(): "long",
    pa.uint64(): "long",
    pa.float16(): "float",
    pa.float32(): "float",
    pa.float64(): "double",
    pa.bool_(): "boolean",
    pa.date32(): "date",
    pa.date64(): "date",
}


def arrow_type_to_iceberg(arrow_type: pa.DataType) -> str:
    """Convert Arrow type to an Iceberg type string.

    Decimal columns are preserved as parameterized ``decimal(p, s)`` — Iceberg
    models decimals natively and both query engines (DuckDB, DataFusion via
    iceberg-datafusion) read them back as Decimal128, so predicate comparisons
    stay exact. Previously decimals fell through to ``string``, silently
    corrupting the data and forcing callers to widen decimals to ``double``
    (which then breaks exact-equality predicates on float representation drift).
    """
    if arrow_type in ARROW_TYPE_MAP:
        return ARROW_TYPE_MAP[arrow_type]
    # Decimal128/Decimal256 carry precision+scale, so they can't be a fixed
    # ARROW_TYPE_MAP key — resolve the parameters off the instance.
    if pa.types.is_decimal(arrow_type):
        return f"decimal({arrow_type.precision}, {arrow_type.scale})"
    if pa.types.is_timestamp(arrow_type):
        return "timestamp"
    if pa.types.is_date(arrow_type):
        return "date"
    if pa.types.is_binary(arrow_type) or pa.types.is_large_binary(arrow_type):
        return "binary"
    if pa.types.is_boolean(arrow_type):
        return "boolean"
    if pa.types.is_integer(arrow_type):
        return "long"
    if pa.types.is_floating(arrow_type):
        return "double"
    # Default to string for unknown types
    return "string"


# Shared across every Catalog instance in the process (see __init__ for why).
# Built lazily so worker config is read at first use, not at import time.
_shared_table_cache: Optional[KeyedTTLCache] = None
_shared_table_cache_lock = threading.Lock()


# Freshness backstop for writers that invalidate over the network (the Rust
# Flight DoPut path, spec ca722af2 D11): a lost invalidation callback must
# degrade to "stale <= this ceiling", never "stale indefinitely".
TABLE_CACHE_TTL_CEILING_SECONDS = 60.0


def _get_shared_table_cache() -> KeyedTTLCache:
    global _shared_table_cache
    if _shared_table_cache is None:
        with _shared_table_cache_lock:
            if _shared_table_cache is None:
                _wc = get_worker_config()
                ttl = _wc.catalog_table_cache_ttl
                if ttl > TABLE_CACHE_TTL_CEILING_SECONDS:
                    logger.warning(
                        "CATALOG_TABLE_CACHE_TTL=%.0fs exceeds the %.0fs "
                        "freshness ceiling the Flight DoPut contract relies "
                        "on (spec ca722af2 D11) — clamping to the ceiling",
                        ttl,
                        TABLE_CACHE_TTL_CEILING_SECONDS,
                    )
                    ttl = TABLE_CACHE_TTL_CEILING_SECONDS
                _shared_table_cache = KeyedTTLCache(
                    ttl_seconds=ttl,
                    max_entries=_wc.catalog_table_cache_max,
                )
    return _shared_table_cache


class Catalog:
    """Manages the Iceberg catalog and table operations with multi-bucket support."""

    def __init__(self):
        self.settings = get_settings()
        self._catalog: Optional[SqlCatalog] = None
        self._bucket_catalogs: dict[str, SqlCatalog] = {}  # Cache catalogs by bucket
        self._storage_repo = None
        self._auditor = None
        self._audit_context: dict[str, Optional[str]] = {}  # User/request context for auditing
        # In-memory listing cache with TTL
        self._listing_cache: dict[str, tuple[float, Any]] = {}
        self._listing_cache_ttl: float = 30.0  # seconds
        # A single Catalog instance is shared across the query ThreadPoolExecutor
        # workers, so the plain-dict caches below need lock guards to avoid
        # check-then-act races ("dict changed size during iteration", KeyError).
        # (The KeyedTTLCache _table_cache is already internally locked.)
        self._listing_cache_lock = threading.Lock()
        self._bucket_catalogs_lock = threading.Lock()
        self._catalog_lock = threading.Lock()
        # READ-ONLY loaded-table cache (C0-F4): get_table(..., use_cache=True)
        # skips the DB lookups + the pyiceberg load_table S3 metadata.json read that
        # otherwise saturates the request threadpool under load. Writers never use it
        # (use_cache defaults False); writes call invalidate_table_cache().
        #
        # PROCESS-WIDE, not per instance. The app builds roughly a dozen
        # independent Catalog objects — one per route module, plus the Iceberg
        # REST adapter — so a per-instance cache means the instance that writes
        # is never the instance that cached the stale copy: the UI adds a column
        # through tables.py while a Trino client reads through the REST
        # adapter's own Catalog and keeps seeing the old schema. Sharing the
        # cache is what makes invalidate_table_cache() actually reach the reader.
        self._table_cache: KeyedTTLCache = _get_shared_table_cache()

    def _get_auditor(self):
        """Lazy-load the catalog auditor."""
        if self._auditor is None:
            try:
                db_uri = get_app_db_uri()
                if db_uri:
                    from core.catalog_auditor import CatalogAuditor
                    self._auditor = CatalogAuditor(db_uri)
            except Exception as e:
                logger.warning(f"Failed to initialize catalog auditor: {e}")
        return self._auditor

    def set_audit_context(
        self,
        user_id: Optional[str] = None,
        user_email: Optional[str] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> None:
        """Set the audit context for subsequent operations.

        Call this method at the start of a request to provide user context
        for audit logging. The context will be used for all catalog operations
        until cleared or overwritten.
        """
        self._audit_context = {
            "user_id": user_id,
            "user_email": user_email,
            "ip_address": ip_address,
            "user_agent": user_agent,
        }

    def clear_audit_context(self) -> None:
        """Clear the audit context."""
        self._audit_context = {}

    def _cache_get(self, key: str) -> Optional[Any]:
        """Get a value from the listing cache if not expired.

        Lock-guarded: the expiry ``del`` is a check-then-act that races with
        concurrent workers sharing this Catalog.
        """
        with self._listing_cache_lock:
            entry = self._listing_cache.get(key)
            if entry is None:
                return None
            cached_at, value = entry
            if time.time() - cached_at > self._listing_cache_ttl:
                del self._listing_cache[key]
                return None
            return value

    def _cache_set(self, key: str, value: Any) -> None:
        """Set a value in the listing cache."""
        with self._listing_cache_lock:
            self._listing_cache[key] = (time.time(), value)

    def _cache_invalidate(self, prefix: Optional[str] = None) -> None:
        """Invalidate cache entries. If prefix is None, clears all."""
        # Guard the read-modify-write against concurrent workers so a snapshot
        # of keys can't be deleted while another thread mutates the dict.
        with self._listing_cache_lock:
            if prefix is None:
                self._listing_cache.clear()
            else:
                keys_to_remove = [k for k in self._listing_cache if k.startswith(prefix)]
                for k in keys_to_remove:
                    del self._listing_cache[k]
        # Any catalog mutation (create/drop/rename/commit) may change table
        # metadata, so drop the loaded-table cache AND the REST response cache
        # too. Clearing all is cheap and correct; entries repopulate lazily.
        # Routed through invalidate_table_cache so both layers stay in step —
        # this is the path a native drop_table takes, and it is what stopped a
        # dropped table still answering 200 over REST for the TTL.
        self.invalidate_table_cache()

    def _audit_log(
        self,
        operation: CatalogOperationType,
        resource_type: CatalogResourceType,
        resource_id: str,
        status: AuditStatus = AuditStatus.SUCCESS,
        error_message: Optional[str] = None,
        metadata: Optional[dict[str, Any]] = None,
        duration_ms: Optional[int] = None,
    ) -> None:
        """Log an audit entry using current context."""
        auditor = self._get_auditor()
        if auditor:
            auditor.log_operation(
                operation=operation,
                resource_type=resource_type,
                resource_id=resource_id,
                user_id=self._audit_context.get("user_id"),
                user_email=self._audit_context.get("user_email"),
                ip_address=self._audit_context.get("ip_address"),
                user_agent=self._audit_context.get("user_agent"),
                status=status,
                error_message=error_message,
                metadata=metadata,
                duration_ms=duration_ms,
            )

        # Publish event to the Event Hub on successful operations
        if status == AuditStatus.SUCCESS:
            self._publish_event(operation, resource_type, resource_id, metadata)

    def _publish_event(
        self,
        operation: CatalogOperationType,
        resource_type: CatalogResourceType,
        resource_id: str,
        metadata: Optional[dict[str, Any]] = None,
    ) -> None:
        """Publish a catalog event to the Event Hub.

        Never raises — failures are logged and silently ignored so that
        catalog operations are never impacted by Event Hub issues.
        """
        try:
            from core.event_hub import get_event_hub
            from core.event_type_mapping import CATALOG_EVENT_MAP

            hub = get_event_hub()
            if hub is None:
                return

            mapping = CATALOG_EVENT_MAP.get(operation)
            if mapping is None:
                return

            stream_key, event_type = mapping

            from models.events import (
                Actor,
                ActorType,
                EventEnvelope,
                EventMetadata,
                Subject,
            )

            # Parse resource identifier for subject fields
            parts = resource_id.split(".")
            catalog_name = parts[0] if len(parts) > 0 else ""
            namespace_name = parts[1] if len(parts) > 1 else ""

            actor_type = ActorType.SYSTEM
            actor_id = self._audit_context.get("user_id") or "system"
            actor_name = self._audit_context.get("user_email") or "system"
            if self._audit_context.get("user_id"):
                actor_type = ActorType.USER

            event = EventEnvelope(
                event_type=event_type,
                source="catalog-service",
                actor=Actor(type=actor_type, id=actor_id, name=actor_name),
                subject=Subject(
                    type=resource_type.value,
                    identifier=resource_id,
                    catalog=catalog_name,
                    namespace=namespace_name,
                ),
                data=metadata or {},
                metadata=EventMetadata(
                    module="catalog",
                    access_level_required="reader",
                ),
            )

            hub.publish(stream_key, event)
        except Exception as e:
            logger.debug("Event Hub publish failed (non-critical): %s", e)

    def _get_storage_repository(self):
        """Lazy-load the storage repository."""
        if self._storage_repo is None:
            db_uri = get_app_db_uri()
            if db_uri:
                from core.storage_repository import StorageRepository

                self._storage_repo = StorageRepository(db_uri)
        return self._storage_repo

    @property
    def catalog(self) -> SqlCatalog:
        """Lazy-load the default catalog connection.

        Double-checked locking: the connection is built OUTSIDE the lock (so a
        slow load never serializes readers) and stored under the lock, with a
        second check so a concurrent initializer wins consistently. Only one
        instance is ever published; a loser's build is discarded.
        """
        if self._catalog is not None:
            return self._catalog

        new_catalog = load_catalog(
            self.settings.catalog.name,
            **{
                "type": "sql",
                "uri": self.settings.catalog.database_uri,
                "warehouse": self.settings.s3.warehouse_path,
                "py-io-impl": iceberg_io_impl(),  # CAT-270: caching FileIO when enabled
                "s3.endpoint": self.settings.s3.endpoint,
                "s3.access-key-id": self.settings.s3.access_key,
                "s3.secret-access-key": self.settings.s3.secret_key,
                "s3.region": self.settings.s3.region,
            },
        )
        with self._catalog_lock:
            if self._catalog is None:
                self._catalog = new_catalog
        return self._catalog

    def _get_catalog_for_bucket(self, bucket: BucketResolution) -> SqlCatalog:
        """Get or create a catalog instance for a specific bucket.

        This allows tables to be stored in different S3 buckets based on tier.
        """
        cache_key = f"{bucket.bucket_name}:{bucket.endpoint}"

        # Fast path: return an already-built catalog under the lock.
        with self._bucket_catalogs_lock:
            existing = self._bucket_catalogs.get(cache_key)
        if existing is not None:
            return existing

        # Build OUTSIDE the lock so a slow load_catalog doesn't serialize other
        # buckets/threads. Use bucket-specific credentials if available,
        # otherwise fall back to default.
        access_key = bucket.access_key_id or self.settings.s3.access_key
        secret_key = bucket.secret_access_key or self.settings.s3.secret_key

        new_catalog = load_catalog(
            self.settings.catalog.name,
            **{
                "type": "sql",
                "uri": self.settings.catalog.database_uri,
                "warehouse": bucket.warehouse_path,
                "py-io-impl": iceberg_io_impl(),  # CAT-270: caching FileIO when enabled
                "s3.endpoint": bucket.endpoint,
                "s3.access-key-id": access_key,
                "s3.secret-access-key": secret_key,
                "s3.region": bucket.region,
            },
        )

        # Publish under the lock, double-checked: if a concurrent caller already
        # inserted this key, discard our build and return the shared instance.
        with self._bucket_catalogs_lock:
            existing = self._bucket_catalogs.get(cache_key)
            if existing is not None:
                return existing
            self._bucket_catalogs[cache_key] = new_catalog

        logger.info(f"Created catalog for bucket: {bucket.bucket_name}")
        return new_catalog

    def resolve_bucket_for_tier(self, tier: StorageTier, namespace: Optional[str] = None) -> Optional[BucketResolution]:
        """Resolve the appropriate bucket for a tier and optional namespace.

        Returns None if no bucket is configured.
        """
        storage_repo = self._get_storage_repository()
        if not storage_repo:
            return None

        if namespace:
            return storage_repo.resolve_bucket(namespace, tier)
        else:
            return storage_repo.get_bucket_for_tier(tier)

    def get_catalog_for_tier(self, tier: StorageTier, namespace: Optional[str] = None) -> SqlCatalog:
        """Get the appropriate catalog for a tier.

        If multi-bucket is enabled and a bucket is configured for this tier,
        returns a catalog configured for that bucket. Otherwise returns the default catalog.
        """
        bucket = self.resolve_bucket_for_tier(tier, namespace)
        if bucket:
            return self._get_catalog_for_bucket(bucket)
        return self.catalog

    def _build_schema(self, table: Table) -> Schema:
        """Convert our Table model to an Iceberg Schema.

        Types parse through PyIceberg (core/iceberg_types.py), so complex
        and parameterized types — decimal(p, s), fixed[n], struct/list/map —
        work on the native path, not just the REST surface.
        """
        from core.iceberg_types import parse_iceberg_type

        fields = []
        for i, f in enumerate(table.fields, start=1):
            fields.append(
                NestedField(
                    field_id=i,
                    name=f.name,
                    field_type=parse_iceberg_type(f.data_type),
                    required=not f.nullable,
                )
            )
        return Schema(*fields)

    def _build_partition_spec(self, table: Table, schema: Schema) -> Optional[PartitionSpec]:
        """Build PyIceberg PartitionSpec from Table model.

        Args:
            table: Table model with partition_by fields
            schema: Iceberg Schema (needed for field IDs)

        Returns:
            PartitionSpec or None if no partitions defined
        """
        if not table.partition_by:
            return None

        # Build field name to field ID mapping
        field_ids = {f.name: f.field_id for f in schema.fields}

        partition_fields = []
        for i, pf in enumerate(table.partition_by):
            # Ensure pf is a PartitionField (should already be converted in Table.__post_init__)
            if isinstance(pf, str):
                pf = PartitionField.from_string(pf)

            # Validate source column exists
            if pf.source_column not in field_ids:
                raise ValueError(
                    f"Partition column '{pf.source_column}' not found in table schema. "
                    f"Available columns: {list(field_ids.keys())}"
                )

            source_id = field_ids[pf.source_column]

            # Map transform type to PyIceberg transform
            if pf.transform == PartitionTransform.IDENTITY:
                transform = IdentityTransform()
            elif pf.transform == PartitionTransform.YEAR:
                transform = YearTransform()
            elif pf.transform == PartitionTransform.MONTH:
                transform = MonthTransform()
            elif pf.transform == PartitionTransform.DAY:
                transform = DayTransform()
            elif pf.transform == PartitionTransform.HOUR:
                transform = HourTransform()
            elif pf.transform == PartitionTransform.BUCKET:
                transform = BucketTransform(pf.transform_arg)
            elif pf.transform == PartitionTransform.TRUNCATE:
                transform = TruncateTransform(pf.transform_arg)
            else:
                raise ValueError(f"Unsupported partition transform: {pf.transform}")

            # Partition field IDs start at 1000 by convention
            partition_fields.append(
                IcebergPartitionField(
                    source_id=source_id,
                    field_id=1000 + i,
                    transform=transform,
                    name=pf.name,
                )
            )

        return PartitionSpec(*partition_fields)

    @track_operation()
    def create_namespace(self, namespace: str, properties: Optional[dict[str, str]] = None) -> str:
        """Create a namespace (catalog.namespace format)."""
        from pyiceberg.exceptions import NamespaceAlreadyExistsError

        try:
            self.catalog.create_namespace(namespace, properties=properties or {})
            self._cache_invalidate()  # invalidate all listing caches
        except NamespaceAlreadyExistsError:
            pass  # Namespace already exists, that's fine

        return namespace

    @track_operation()
    def create_namespace_from_models(self, catalog: CatalogModel, namespace_model: Namespace) -> str:
        """Create a namespace from catalog/namespace models.

        If multi-bucket storage is enabled, creates namespace in the appropriate bucket.
        """
        start_time = time.perf_counter()
        namespace = f"{catalog.name}.{namespace_model.name}"
        properties = {
            "catalog": catalog.name,
            "quality": namespace_model.quality.value,
            "description": namespace_model.description or "",
        }

        # Get the appropriate catalog based on tier
        tier = StorageTier(namespace_model.quality.value)
        target_catalog = self.get_catalog_for_tier(tier, namespace)

        from pyiceberg.exceptions import NamespaceAlreadyExistsError

        try:
            target_catalog.create_namespace(namespace, properties=properties)
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.CREATE_NAMESPACE,
                resource_type=CatalogResourceType.NAMESPACE,
                resource_id=namespace,
                metadata={"tier": namespace_model.quality.value},
                duration_ms=duration_ms,
            )
        except NamespaceAlreadyExistsError:
            pass
        except Exception as e:
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.CREATE_NAMESPACE,
                resource_type=CatalogResourceType.NAMESPACE,
                resource_id=namespace,
                status=AuditStatus.ERROR,
                error_message=str(e),
                duration_ms=duration_ms,
            )
            raise

        return namespace

    @track_operation()
    def create_table(self, catalog: CatalogModel, namespace_model: Namespace, table: Table) -> str:
        """Create an Iceberg table from our Table model.

        If multi-bucket storage is enabled, creates table in the bucket
        configured for the namespace's quality tier.

        Supports partition specifications via table.partition_by.
        """
        start_time = time.perf_counter()
        namespace = f"{catalog.name}.{namespace_model.name}"
        full_name = f"{namespace}.{table.name}"

        # Get the appropriate catalog based on tier
        tier = StorageTier(namespace_model.quality.value)
        target_catalog = self.get_catalog_for_tier(tier, namespace)

        # Ensure namespace exists in target catalog
        self.create_namespace_from_models(catalog, namespace_model)

        # Check if table exists
        existing_tables = [t[2] for t in target_catalog.list_tables(namespace)]
        if table.name in existing_tables:
            return full_name

        schema = self._build_schema(table)

        # Build partition spec
        partition_spec = self._build_partition_spec(table, schema)

        # Build properties including bucket info if multi-bucket enabled
        properties = {
            "description": table.description or "",
            "catalog": catalog.name,
            "namespace": namespace_model.name,
            "quality": namespace_model.quality.value,
        }

        # Add bucket info to properties for traceability
        bucket = self.resolve_bucket_for_tier(tier, namespace)
        if bucket:
            properties["storage.bucket"] = bucket.bucket_name
            properties["storage.resolution_method"] = bucket.resolution_method

        # Add partition info for metadata visibility
        if table.partition_by:
            properties["partition.spec"] = ",".join(
                pf.to_spec_string() if isinstance(pf, PartitionField) else str(pf)
                for pf in table.partition_by
            )

        # Create table with optional partition spec
        create_kwargs: dict[str, Any] = {
            "identifier": full_name,
            "schema": schema,
            "properties": properties,
        }
        if partition_spec:
            create_kwargs["partition_spec"] = partition_spec

        try:
            target_catalog.create_table(**create_kwargs)
            self._cache_invalidate()  # invalidate all listing caches
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.CREATE_TABLE,
                resource_type=CatalogResourceType.TABLE,
                resource_id=full_name,
                metadata={
                    "field_count": len(table.fields),
                    "tier": namespace_model.quality.value,
                    "partitioned": bool(table.partition_by),
                },
                duration_ms=duration_ms,
            )
        except Exception as e:
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.CREATE_TABLE,
                resource_type=CatalogResourceType.TABLE,
                resource_id=full_name,
                status=AuditStatus.ERROR,
                error_message=str(e),
                duration_ms=duration_ms,
            )
            raise

        return full_name

    @track_operation()
    def create_table_from_arrow(
        self,
        namespace: str,
        table_name: str,
        arrow_schema: pa.Schema,
        properties: Optional[dict[str, str]] = None,
        tier: Optional[StorageTier] = None,
        force: bool = False,
        partition_by: Optional[list[PartitionField]] = None,
    ) -> str:
        """Create an Iceberg table from an Arrow schema.

        Args:
            namespace: The namespace (catalog.namespace format)
            table_name: Name for the new table
            arrow_schema: PyArrow schema defining the table structure
            properties: Optional table properties
            tier: Optional quality tier for bucket routing (defaults to bronze)
            force: Skip existence check (use after dropping a table)
            partition_by: Optional list of PartitionField objects for partitioning
        """
        target_catalog, tier = self._arrow_table_target(namespace, tier)
        full_name = f"{namespace}.{table_name}"

        # Check if table exists (skip if force=True)
        if not force:
            existing_tables = [t[2] for t in target_catalog.list_tables(namespace)]
            if table_name in existing_tables:
                return full_name

        target_catalog.create_table(
            **self._arrow_table_definition(
                namespace, table_name, arrow_schema, properties, tier, partition_by
            )
        )
        return full_name

    @track_operation()
    def replace_table_from_arrow(
        self,
        namespace: str,
        table_name: str,
        data: pa.Table,
        properties: Optional[dict[str, str]] = None,
        partition_by: Optional[list[PartitionField]] = None,
    ) -> str:
        """Replace a table (schema, partitioning, properties and rows) atomically.

        The replacement is written in full while the old table stays in place,
        then swapped in with one catalog update. If anything fails before that
        update, the old table is unchanged. Creates the table when absent.
        Last writer wins: rows appended or a drop made while the replacement is
        being written are superseded by it.
        Snapshot history is not carried over, and the old table's files stay in
        storage, as with a plain drop.
        """
        full_name = f"{namespace}.{table_name}"
        start_time = time.perf_counter()
        audit: dict[str, Any] = {
            "operation": CatalogOperationType.UPDATE_TABLE,
            "resource_type": CatalogResourceType.TABLE,
            "resource_id": full_name,
            "metadata": {"action": "replace", "rows": data.num_rows},
        }
        try:
            target_catalog, tier = self._arrow_table_target(namespace, None)
            new_table = self._stage_table(
                target_catalog, namespace, table_name,
                self._arrow_table_definition(
                    namespace, table_name, data.schema, properties, tier, partition_by
                ),
            )
            # The staged table is never registered under a temporary name: data
            # policies are keyed by table name and would not cover it.
            # A plain Transaction: CreateTableTransaction would add the schema,
            # partition spec and sort order a second time.
            staged = Transaction(new_table)
            staged.append(data)
            ToOutputFile.table_metadata(
                staged.table_metadata, new_table.io.new_output(new_table.metadata_location)
            )
            self._swap_table_metadata(
                target_catalog, namespace, table_name, new_table.metadata_location
            )
        except Exception as e:
            self._audit_log(
                **audit,
                status=AuditStatus.ERROR,
                error_message=str(e),
                duration_ms=int((time.perf_counter() - start_time) * 1000),
            )
            raise
        self._cache_invalidate()
        self._audit_log(**audit, duration_ms=int((time.perf_counter() - start_time) * 1000))
        return full_name

    @staticmethod
    def _stage_table(
        target_catalog: SqlCatalog, namespace: str, table_name: str, definition: dict[str, Any]
    ) -> StagedTable:
        """Build an unregistered table where SqlCatalog.create_table would put it.

        SqlCatalog.create_table_transaction would do this, but it rejects
        "catalog.namespace" (hierarchical) identifiers.
        """
        properties = definition["properties"]
        location = target_catalog._resolve_table_location(None, namespace, table_name)
        metadata_location = load_location_provider(
            table_location=location, table_properties=properties
        ).new_table_metadata_file_location()
        return StagedTable(
            identifier=(*namespace.split("."), table_name),
            metadata=new_table_metadata(
                location=location,
                schema=definition["schema"],
                partition_spec=definition.get("partition_spec", UNPARTITIONED_PARTITION_SPEC),
                sort_order=UNSORTED_SORT_ORDER,
                properties=properties,
            ),
            metadata_location=metadata_location,
            io=load_file_io(properties=target_catalog.properties, location=metadata_location),
            catalog=target_catalog,
        )

    def _swap_table_metadata(
        self, target_catalog: SqlCatalog, namespace: str, table_name: str, metadata_location: str
    ) -> None:
        """Point a table at new metadata in one statement, or register it if absent."""
        with Session(target_catalog.engine) as session:
            swapped = session.execute(
                update(IcebergTables)
                .where(
                    IcebergTables.catalog_name == target_catalog.name,
                    IcebergTables.table_namespace == namespace,
                    IcebergTables.table_name == table_name,
                )
                .values(
                    previous_metadata_location=IcebergTables.metadata_location,
                    metadata_location=metadata_location,
                )
                .execution_options(synchronize_session=False)
            ).rowcount
            session.commit()
        if not swapped:
            target_catalog.register_table(f"{namespace}.{table_name}", metadata_location)

    def _arrow_table_target(
        self, namespace: str, tier: Optional[StorageTier]
    ) -> tuple[SqlCatalog, StorageTier]:
        """Resolve the catalog and tier for a new table, creating its namespace."""
        # Determine tier from namespace or default to bronze
        if tier is None:
            # Try to extract tier from namespace (e.g., "baseball.bronze" -> bronze)
            parts = namespace.split(".")
            if len(parts) >= 2:
                try:
                    tier = StorageTier(parts[1].lower())
                except ValueError:
                    tier = StorageTier.BRONZE
            else:
                tier = StorageTier.BRONZE

        # Get the appropriate catalog based on tier
        target_catalog = self.get_catalog_for_tier(tier, namespace)

        # Ensure namespace exists
        from pyiceberg.exceptions import NamespaceAlreadyExistsError

        try:
            target_catalog.create_namespace(namespace, properties={})
        except NamespaceAlreadyExistsError:
            pass
        return target_catalog, tier

    def _arrow_table_definition(
        self,
        namespace: str,
        table_name: str,
        arrow_schema: pa.Schema,
        properties: Optional[dict[str, str]],
        tier: StorageTier,
        partition_by: Optional[list[PartitionField]],
    ) -> dict[str, Any]:
        """Build the PyIceberg create-table arguments for an Arrow schema."""
        # Convert Arrow schema to Iceberg schema. Parse through PyIceberg
        # (core/iceberg_types.py) rather than the primitive-only TYPE_MAP so
        # parameterized types — notably decimal(p, s) — survive inference
        # instead of collapsing to string.
        from core.iceberg_types import parse_iceberg_type

        fields = []
        for i, arrow_field in enumerate(arrow_schema, start=1):
            iceberg_type_name = arrow_type_to_iceberg(arrow_field.type)
            try:
                iceberg_type = parse_iceberg_type(iceberg_type_name)
            except ValueError:
                iceberg_type = StringType()
            fields.append(
                NestedField(
                    field_id=i,
                    name=arrow_field.name,
                    field_type=iceberg_type,
                    required=not arrow_field.nullable,
                )
            )

        schema = Schema(*fields)

        # Build partition spec if partitioning is specified
        partition_spec = None
        if partition_by:
            # Create a temporary Table model to reuse _build_partition_spec
            temp_table = Table(name=table_name, partition_by=partition_by)
            partition_spec = self._build_partition_spec(temp_table, schema)

        # Build properties with bucket info
        table_properties = dict(properties or {})
        bucket = self.resolve_bucket_for_tier(tier, namespace)
        if bucket:
            table_properties["storage.bucket"] = bucket.bucket_name
            table_properties["storage.resolution_method"] = bucket.resolution_method

        # Add partition info for metadata visibility
        if partition_by:
            table_properties["partition.spec"] = ",".join(
                pf.to_spec_string() for pf in partition_by
            )

        # Create table with optional partition spec
        create_kwargs: dict[str, Any] = {
            "identifier": f"{namespace}.{table_name}",
            "schema": schema,
            "properties": table_properties,
        }
        if partition_spec:
            create_kwargs["partition_spec"] = partition_spec
        return create_kwargs

    @track_operation()
    def get_table(self, table_identifier: str, use_cache: bool = False):
        """Get an Iceberg table by its full identifier (catalog.namespace.table).

        Uses the appropriate catalog with correct S3 credentials based on the
        table's namespace quality tier (bronze/silver/gold).

        Args:
            use_cache: when True, serve/store the loaded table in a short-TTL
                READ-ONLY cache (C0-F4: avoids the DB + S3 metadata.json read on the
                hot path). MUST stay False for any caller that will write/commit to
                the table — a cached table is a point-in-time snapshot and committing
                against a stale one is unsafe. Writes call invalidate_table_cache().
        """
        if use_cache:
            cached = self._table_cache.get(table_identifier)
            if cached is not None:
                return cached

        table = self._load_table(table_identifier)

        if use_cache and table is not None:
            self._table_cache.set(table_identifier, table)
        return table

    def _load_table(self, table_identifier: str):
        """Load a table fresh from the catalog (no cache). See get_table()."""
        # Parse identifier to get namespace
        parts = table_identifier.split(".")
        if len(parts) >= 2:
            namespace = f"{parts[0]}.{parts[1]}"

            # Get namespace properties to determine quality tier
            props = self.get_namespace_properties(namespace)
            tier_name = props.get("quality", "bronze").lower()

            try:
                tier = StorageTier(tier_name)
                # Use bucket-specific catalog with correct credentials
                bucket = self.resolve_bucket_for_tier(tier, namespace)
                if bucket:
                    logger.debug(f"Loading table {table_identifier} from bucket {bucket.bucket_name}")
                    target_catalog = self._get_catalog_for_bucket(bucket)
                    return target_catalog.load_table(table_identifier)
            except ValueError:
                # Not a recognized tier, fall back to default catalog
                logger.debug(f"Unknown tier '{tier_name}' for {table_identifier}, using default catalog")

        # Fall back to default catalog
        return self.catalog.load_table(table_identifier)

    def invalidate_table_cache(self, table_identifier: Optional[str] = None) -> None:
        """Evict a table (or all tables) from BOTH caches that can go stale.

        Call after any write/commit/schema-change/drop so readers see the new
        state before either TTL would expire:

        1. the in-process READ-ONLY get_table cache, shared by every Catalog
           instance in this process;
        2. the Valkey cache of Iceberg REST ``loadTable`` responses, which sits
           one layer further out and is what an external engine actually reads.

        Both matter: clearing only (1) still left Trino/Spark reading a cached
        pre-write response, and clearing only (2) left the UI's own reads stale.
        Other PODS keep their own in-process cache, so the short TTL remains the
        cross-pod staleness bound — the Valkey layer, being shared, does not
        have that gap.
        """
        if table_identifier is None:
            self._table_cache.clear()
        else:
            self._table_cache.invalidate(table_identifier)

        # Fail-safe: a cache problem must never break the write that triggered it.
        try:
            from core import iceberg_rest_cache

            if table_identifier is None:
                iceberg_rest_cache.invalidate_all()
            else:
                iceberg_rest_cache.invalidate_identifier(table_identifier)
        except Exception as e:
            logger.warning(f"REST response cache invalidation failed: {e}")

    def get_table_schema(self, table_identifier: str) -> list[dict[str, Any]]:
        """Get table schema as a list of field dictionaries."""
        table = self.get_table(table_identifier, use_cache=True)
        return [
            {
                "name": field.name,
                "type": str(field.field_type),
                "nullable": not field.required,
                "field_id": field.field_id,
            }
            for field in table.schema().fields
        ]

    def get_table_metadata(self, table_identifier: str) -> dict[str, Any]:
        """Get table metadata including properties and location."""
        table = self.get_table(table_identifier, use_cache=True)
        return {
            "identifier": table_identifier,
            "location": table.location(),
            "properties": dict(table.properties),
            # Convert snapshot_id to string to preserve precision (64-bit integers exceed JS Number.MAX_SAFE_INTEGER)
            "current_snapshot_id": str(table.current_snapshot().snapshot_id) if table.current_snapshot() else None,
        }

    def get_table_snapshots(self, table_identifier: str) -> list[dict[str, Any]]:
        """Get list of table snapshots."""
        table = self.get_table(table_identifier, use_cache=True)
        snapshots = []
        for snapshot in table.snapshots():
            snapshots.append(
                {
                    # Convert to string to preserve precision (64-bit integers exceed JS Number.MAX_SAFE_INTEGER)
                    "snapshot_id": str(snapshot.snapshot_id),
                    "parent_snapshot_id": str(snapshot.parent_snapshot_id) if snapshot.parent_snapshot_id else None,
                    "timestamp_ms": snapshot.timestamp_ms,
                    "operation": snapshot.summary.operation if snapshot.summary else None,
                    "summary": snapshot.summary.model_dump() if snapshot.summary else {},
                }
            )
        return snapshots

    def get_partition_spec(self, table_identifier: str) -> list[dict[str, Any]]:
        """Get the partition specification for a table.

        Returns:
            List of partition field definitions with transform info.
            Empty list if table is not partitioned.
        """
        table = self.get_table(table_identifier)
        spec = table.spec()

        if not spec.fields:
            return []

        schema = table.schema()
        field_names = {f.field_id: f.name for f in schema.fields}

        result = []
        for pf in spec.fields:
            source_name = field_names.get(pf.source_id, f"field_{pf.source_id}")
            transform_name = type(pf.transform).__name__.replace("Transform", "").lower()

            field_info: dict[str, Any] = {
                "field_id": pf.field_id,
                "source_column": source_name,
                "transform": transform_name,
                "name": pf.name,
            }

            # Add transform argument for bucket/truncate
            if hasattr(pf.transform, "num_buckets"):
                field_info["transform_arg"] = pf.transform.num_buckets
            elif hasattr(pf.transform, "width"):
                field_info["transform_arg"] = pf.transform.width

            result.append(field_info)

        return result

    @track_operation()
    def list_namespaces(self) -> list[str]:
        """List all namespaces in the catalog (two-level: catalog.namespace)."""
        cached = self._cache_get("namespaces:all")
        if cached is not None:
            return list(cached)  # return copy

        result = []
        # Get top-level namespaces (catalogs)
        for catalog_ns in self.catalog.list_namespaces():
            # Get sub-namespaces within the catalog
            sub_namespaces = self.catalog.list_namespaces(catalog_ns)
            for ns in sub_namespaces:
                result.append(".".join(ns))

        self._cache_set("namespaces:all", result)
        return list(result)  # return copy

    @track_operation()
    def list_all_tables(self) -> list[str]:
        """List all tables across all namespaces."""
        result = []
        for namespace in self.list_namespaces():
            for table_tuple in self.catalog.list_tables(namespace):
                result.append(".".join(table_tuple))
        return result

    @track_operation()
    def list_tables(self, namespace: str) -> list[str]:
        """List all tables in a namespace."""
        cache_key = f"tables:{namespace}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return list(cached)  # return copy

        result = [t[2] for t in self.catalog.list_tables(namespace)]
        self._cache_set(cache_key, result)
        return list(result)  # return copy

    @track_operation()
    def register_table(
        self,
        namespace: str,
        table_name: str,
        metadata_location: str,
        namespace_properties: Optional[dict[str, str]] = None,
        bucket_id: Optional[Any] = None,
    ) -> str:
        """Register an existing Iceberg table by pointing at its metadata.json.

        Unlike create_table, this adopts a table whose data and metadata already exist
        in S3. The namespace is created if it doesn't exist.

        Args:
            namespace: Two-level namespace in "catalog.namespace" form
            table_name: Table name (no dots)
            metadata_location: Full s3://... URL to the table's metadata.json
            namespace_properties: Optional properties if the namespace must be created
            bucket_id: Optional storage bucket ID. When set, registration uses the
                catalog instance configured with that bucket's credentials — required
                when adopting a table in a bucket whose credentials differ from the
                default catalog's.

        Returns:
            Fully-qualified table identifier "catalog.namespace.table"
        """
        from pyiceberg.exceptions import NamespaceAlreadyExistsError, TableAlreadyExistsError

        start_time = time.perf_counter()
        full_name = f"{namespace}.{table_name}"

        # Pick the catalog instance — use bucket-specific creds when provided so
        # PyIceberg can read metadata.json from the right S3 account. Also
        # infer the quality tier from the bucket so the namespace created on
        # adopt gets the right tier (otherwise the UI falls back to "gold").
        target_catalog = self.catalog
        inferred_tier: Optional[str] = None
        if bucket_id is not None:
            storage_repo = self._get_storage_repository()
            if storage_repo is not None:
                bucket_with_creds = storage_repo.get_bucket_with_credentials(bucket_id)
                if bucket_with_creds is not None:
                    bucket_resolution = BucketResolution(
                        bucket_id=bucket_with_creds.id,
                        bucket_name=bucket_with_creds.bucket_name,
                        endpoint=bucket_with_creds.endpoint,
                        warehouse_prefix=bucket_with_creds.warehouse_prefix,
                        warehouse_path=f"s3://{bucket_with_creds.bucket_name}/{bucket_with_creds.warehouse_prefix}",
                        region=bucket_with_creds.region,
                        resolution_method="explicit",
                        access_key_id=bucket_with_creds.access_key_id,
                        secret_access_key=bucket_with_creds.secret_access_key,
                    )
                    target_catalog = self._get_catalog_for_bucket(bucket_resolution)
                    if bucket_with_creds.tiers:
                        inferred_tier = bucket_with_creds.tiers[0].value

        # Merge inferred tier into namespace properties without overriding
        # anything the caller explicitly set.
        effective_ns_props: dict[str, str] = dict(namespace_properties or {})
        if inferred_tier and "quality" not in effective_ns_props:
            effective_ns_props["quality"] = inferred_tier

        try:
            target_catalog.create_namespace(namespace, properties=effective_ns_props)
        except NamespaceAlreadyExistsError:
            # Namespace already exists — backfill the quality property only if
            # it's missing, never overwrite an explicit tier the user already set.
            if "quality" in effective_ns_props:
                try:
                    existing = target_catalog.load_namespace_properties(namespace)
                    if "quality" not in existing:
                        target_catalog.update_namespace_properties(
                            namespace,
                            removals=set(),
                            updates={"quality": effective_ns_props["quality"]},
                        )
                except Exception as e:
                    logger.warning(
                        f"Could not backfill quality tier for namespace {namespace}: {e}"
                    )

        try:
            target_catalog.register_table(full_name, metadata_location)
            self._cache_invalidate()
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.REGISTER_TABLE,
                resource_type=CatalogResourceType.TABLE,
                resource_id=full_name,
                metadata={"metadata_location": metadata_location},
                duration_ms=duration_ms,
            )
        except TableAlreadyExistsError:
            raise ValueError(f"Table already exists in catalog: {full_name}")
        except Exception as e:
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.REGISTER_TABLE,
                resource_type=CatalogResourceType.TABLE,
                resource_id=full_name,
                status=AuditStatus.ERROR,
                error_message=str(e),
                duration_ms=duration_ms,
            )
            raise

        return full_name

    def _tier_catalog_for_identifier(self, table_identifier: str) -> SqlCatalog:
        """Resolve the tier-aware catalog for a table identifier.

        File-level operations (purge) need the catalog configured with the
        namespace's bucket credentials; falls back to the default catalog.
        """
        try:
            namespace = table_identifier.rsplit(".", 1)[0]
            props = self.get_namespace_properties(namespace)
            tier = StorageTier(props.get("quality", "bronze").lower())
            return self.get_catalog_for_tier(tier, namespace)
        except Exception as e:
            logger.warning(
                f"Tier resolution failed for {table_identifier}, "
                f"using default catalog: {e}"
            )
            return self.catalog

    @track_operation()
    def drop_table(self, table_identifier: str, purge: bool = False) -> None:
        """Drop a table from the catalog.

        Args:
            table_identifier: Full catalog.namespace.table identifier
            purge: If True, also delete the table's data and metadata files
                   (Iceberg DROP TABLE PURGE semantics)
        """
        start_time = time.perf_counter()
        operation = (
            CatalogOperationType.PURGE_TABLE
            if purge
            else CatalogOperationType.DROP_TABLE
        )
        try:
            if purge:
                # purge_table deletes data/metadata files, so it must run on
                # the catalog holding the namespace's bucket credentials.
                self._tier_catalog_for_identifier(table_identifier).purge_table(
                    table_identifier
                )
            else:
                self.catalog.drop_table(table_identifier)
            self._cache_invalidate()  # invalidate all listing caches
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=operation,
                resource_type=CatalogResourceType.TABLE,
                resource_id=table_identifier,
                duration_ms=duration_ms,
            )
        except Exception as e:
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=operation,
                resource_type=CatalogResourceType.TABLE,
                resource_id=table_identifier,
                status=AuditStatus.ERROR,
                error_message=str(e),
                duration_ms=duration_ms,
            )
            raise

    def list_table_metadata_locations(self) -> list[tuple[str, str]]:
        """``(identifier, metadata_location)`` for every table in the catalog DB.

        One query, no S3 reads. All tier catalogs share this database, so the
        default catalog's engine sees every table (CAT-287 H1 overlap checks).
        """
        from pyiceberg.catalog.sql import IcebergTables
        from sqlalchemy import select
        from sqlalchemy.orm import Session

        stmt = select(
            IcebergTables.table_namespace,
            IcebergTables.table_name,
            IcebergTables.metadata_location,
        )
        with Session(self.catalog.engine) as session:
            rows = session.execute(stmt).all()
        return [(f"{ns}.{name}", location) for ns, name, location in rows if location]

    def table_exists(self, table_identifier: str) -> bool:
        """Check if a table exists."""
        try:
            self.catalog.load_table(table_identifier)
            return True
        except Exception:
            return False

    @track_operation()
    def get_catalog_tree(self) -> dict[str, Any]:
        """Get full catalog hierarchy as a tree structure."""
        tree: dict[str, Any] = {}

        for namespace in self.list_namespaces():
            parts = namespace.split(".")
            if len(parts) >= 2:
                catalog_name, namespace_name = parts[0], parts[1]
                if catalog_name not in tree:
                    tree[catalog_name] = {"namespaces": {}}
                if namespace_name not in tree[catalog_name]["namespaces"]:
                    # Get namespace properties to extract quality tier
                    props = self.get_namespace_properties(namespace)
                    quality = props.get("quality", "bronze")
                    tree[catalog_name]["namespaces"][namespace_name] = {"tables": [], "quality": quality, "fusionTables": []}

                tables = self.list_tables(namespace)
                tree[catalog_name]["namespaces"][namespace_name]["tables"] = tables

        # Annotate fusion tables
        try:
            from config.settings import get_catalog_db_uri

            uri = get_catalog_db_uri()
            if uri:
                from core.fusion_repository import FusionRepository

                repo = FusionRepository(uri)
                for ident in repo.list_all_identifiers():
                    parts = ident.split(".")
                    if len(parts) == 3:
                        cat, ns, tbl = parts
                        if cat in tree and ns in tree[cat]["namespaces"]:
                            ns_node = tree[cat]["namespaces"][ns]
                            ns_node.setdefault("fusionTables", [])
                            if tbl in ns_node["tables"]:
                                ns_node["fusionTables"].append(tbl)
        except Exception as e:
            logger.debug(f"Could not annotate fusion tables: {e}")

        return tree

    def get_namespace_properties(self, namespace: str) -> dict[str, str]:
        """Get properties of a namespace."""
        cache_key = f"ns_props:{namespace}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return dict(cached)  # return copy

        try:
            props = self.catalog.load_namespace_properties(namespace)
            result = dict(props) if props else {}
            self._cache_set(cache_key, result)
            return dict(result)  # return copy
        except Exception:
            return {}

    def get_catalog_info(self, catalog_name: str) -> dict[str, Any]:
        """Get information about a catalog (top-level namespace)."""
        namespaces = []
        table_count = 0

        # Find all namespaces in this catalog
        for namespace in self.list_namespaces():
            parts = namespace.split(".")
            if len(parts) >= 2 and parts[0] == catalog_name:
                ns_name = parts[1]
                ns_tables = self.list_tables(namespace)
                namespaces.append({
                    "name": ns_name,
                    "table_count": len(ns_tables),
                })
                table_count += len(ns_tables)

        return {
            "catalog": catalog_name,
            "namespace_count": len(namespaces),
            "table_count": table_count,
            "namespaces": namespaces,
        }

    def _load_table_info(self, namespace: str, table_name: str) -> dict[str, Any]:
        """Load full info for a single table including snapshot."""
        try:
            table = self.get_table(f"{namespace}.{table_name}")
            snapshot = table.current_snapshot()
            return {
                "name": table_name,
                "location": table.location(),
                # Convert to string to preserve precision (64-bit integers exceed JS Number.MAX_SAFE_INTEGER)
                "current_snapshot_id": str(snapshot.snapshot_id) if snapshot else None,
                "last_updated_ms": snapshot.timestamp_ms if snapshot else None,
            }
        except Exception as e:
            logger.warning(f"Failed to load table {namespace}.{table_name}: {e}")
            return {"name": table_name, "error": "Failed to load"}

    def get_namespace_info(
        self, catalog_name: str, namespace_name: str, include_snapshots: bool = False
    ) -> dict[str, Any]:
        """Get information about a namespace.

        Args:
            catalog_name: The catalog name
            namespace_name: The namespace name
            include_snapshots: If True, load full table metadata including snapshots.
                              If False (default), only return table names for fast listing.
        """
        namespace = f"{catalog_name}.{namespace_name}"
        props = self.get_namespace_properties(namespace)
        tables = self.list_tables(namespace)

        if include_snapshots and tables:
            # Load table info sequentially to avoid thread-safety issues with PyIceberg
            # Each table load requires catalog database access which isn't thread-safe
            table_info = []
            for table_name in sorted(tables):
                table_info.append(self._load_table_info(namespace, table_name))
        else:
            # Fast path: just return table names without loading full metadata
            # This is the default and recommended for listing views
            table_info = [{"name": name} for name in sorted(tables)]

        return {
            "namespace": namespace,
            "catalog": catalog_name,
            "namespace_name": namespace_name,
            "properties": props,
            "table_count": len(tables),
            "tables": table_info,
        }

    def get_full_table_metadata(self, table_identifier: str) -> dict[str, Any]:
        """Get comprehensive table metadata including snapshots and statistics."""
        table = self.get_table(table_identifier, use_cache=True)
        snapshot = table.current_snapshot()

        # Get schema info
        schema_fields = [
            {
                "field_id": field.field_id,
                "name": field.name,
                "type": str(field.field_type),
                "nullable": not field.required,
            }
            for field in table.schema().fields
        ]

        # Get snapshot history
        snapshots = []
        for snap in table.snapshots():
            snapshots.append({
                # Convert to string to preserve precision (64-bit integers exceed JS Number.MAX_SAFE_INTEGER)
                "snapshot_id": str(snap.snapshot_id),
                "parent_snapshot_id": str(snap.parent_snapshot_id) if snap.parent_snapshot_id else None,
                "timestamp_ms": snap.timestamp_ms,
                "operation": snap.summary.operation if snap.summary else None,
                "summary": snap.summary.model_dump() if snap.summary else {},
            })

        # Parse table identifier
        parts = table_identifier.split(".")
        catalog_name = parts[0] if len(parts) > 0 else ""
        namespace_name = parts[1] if len(parts) > 1 else ""
        table_name = parts[2] if len(parts) > 2 else ""

        return {
            "identifier": table_identifier,
            "catalog": catalog_name,
            "namespace": namespace_name,
            "table": table_name,
            "location": table.location(),
            "properties": dict(table.properties),
            "schema": schema_fields,
            # Convert to string to preserve precision (64-bit integers exceed JS Number.MAX_SAFE_INTEGER)
            "current_snapshot_id": str(snapshot.snapshot_id) if snapshot else None,
            "last_updated_ms": snapshot.timestamp_ms if snapshot else None,
            "snapshot_count": len(snapshots),
            "snapshots": snapshots,
        }

    # =========================================================================
    # Time Travel Methods
    # =========================================================================

    def get_snapshot_at_timestamp(
        self,
        table_identifier: str,
        timestamp: datetime,
    ) -> Optional[int]:
        """Get the snapshot ID that was current at a given timestamp.

        Args:
            table_identifier: Full table path (catalog.namespace.table)
            timestamp: Point in time to query

        Returns:
            Snapshot ID or None if no snapshot existed at that time
        """
        table = self.get_table(table_identifier)
        timestamp_ms = int(timestamp.timestamp() * 1000)

        # Find the snapshot that was current at the given timestamp
        # (latest snapshot with timestamp <= requested timestamp)
        valid_snapshot = None
        for snapshot in table.snapshots():
            if snapshot.timestamp_ms <= timestamp_ms:
                if valid_snapshot is None or snapshot.timestamp_ms > valid_snapshot.timestamp_ms:
                    valid_snapshot = snapshot

        return valid_snapshot.snapshot_id if valid_snapshot else None

    @track_operation()
    def scan_table_at_snapshot(
        self,
        table_identifier: str,
        snapshot_id: int,
        columns: Optional[list[str]] = None,
        row_filter: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> "pa.Table":
        """Scan a table at a specific snapshot.

        Args:
            table_identifier: Full table path
            snapshot_id: Snapshot ID to read from
            columns: Columns to select (all if None)
            row_filter: Filter expression
            limit: Max rows to return

        Returns:
            PyArrow Table with query results
        """
        table = self.get_table(table_identifier)

        # Validate snapshot exists
        valid_ids = {s.snapshot_id for s in table.snapshots()}
        if snapshot_id not in valid_ids:
            raise ValueError(
                f"Snapshot {snapshot_id} not found. "
                f"Valid snapshots: {sorted(valid_ids)}"
            )

        # Build scan kwargs
        scan_kwargs: dict[str, Any] = {"snapshot_id": snapshot_id}

        if columns:
            scan_kwargs["selected_fields"] = tuple(columns)

        if row_filter:
            scan_kwargs["row_filter"] = row_filter

        if limit:
            scan_kwargs["limit"] = limit

        scan = table.scan(**scan_kwargs)
        return scan.to_arrow()

    @track_operation()
    def rollback_table(
        self,
        table_identifier: str,
        snapshot_id: int,
    ) -> dict[str, Any]:
        """Rollback a table to a previous snapshot.

        WARNING: This operation modifies the table's current state.
        All data written after the target snapshot will become invisible.

        Args:
            table_identifier: Full table path
            snapshot_id: Snapshot to rollback to

        Returns:
            Dict with rollback result info
        """
        start_time = time.perf_counter()
        table = self.get_table(table_identifier)

        # Validate snapshot exists
        valid_ids = {s.snapshot_id for s in table.snapshots()}
        if snapshot_id not in valid_ids:
            raise ValueError(
                f"Snapshot {snapshot_id} not found. "
                f"Valid snapshots: {sorted(valid_ids)}"
            )

        current_snapshot = table.current_snapshot()
        old_snapshot_id = current_snapshot.snapshot_id if current_snapshot else None

        try:
            # Perform rollback using manage_snapshots
            table.manage_snapshots().rollback_to_snapshot(snapshot_id).commit()

            # Reload table to get updated state
            table = self.get_table(table_identifier)
            new_snapshot = table.current_snapshot()
            new_snapshot_id = new_snapshot.snapshot_id if new_snapshot else None

            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.ROLLBACK_TABLE,
                resource_type=CatalogResourceType.TABLE,
                resource_id=table_identifier,
                metadata={
                    "previous_snapshot_id": old_snapshot_id,
                    "target_snapshot_id": snapshot_id,
                    "new_snapshot_id": new_snapshot_id,
                },
                duration_ms=duration_ms,
            )

            return {
                "table": table_identifier,
                # Convert to string to preserve precision (64-bit integers exceed JS Number.MAX_SAFE_INTEGER)
                "previous_snapshot_id": str(old_snapshot_id) if old_snapshot_id else None,
                "current_snapshot_id": str(new_snapshot_id) if new_snapshot_id else None,
                "rolled_back_to": str(snapshot_id),
                "success": True,
            }
        except Exception as e:
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.ROLLBACK_TABLE,
                resource_type=CatalogResourceType.TABLE,
                resource_id=table_identifier,
                status=AuditStatus.ERROR,
                error_message=str(e),
                metadata={"target_snapshot_id": snapshot_id},
                duration_ms=duration_ms,
            )
            raise

    # =========================================================================
    # Schema Evolution Methods
    # =========================================================================

    @track_operation()
    def add_column(
        self,
        table_identifier: str,
        column_name: str,
        data_type: str,
        nullable: bool = True,
        doc: Optional[str] = None,
        after: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Add a new column to a table.

        Args:
            table_identifier: Full table path (catalog.namespace.table)
            column_name: Name of the new column
            data_type: Type of the column (string, long, double, etc.)
            nullable: Whether the column allows nulls (default: True)
            doc: Optional documentation for the column
            after: Optional column name to position new column after

        Returns:
            Updated schema as list of field dictionaries

        Raises:
            ValueError: If column already exists or type is invalid
        """
        import re

        start_time = time.perf_counter()
        resource_id = f"{table_identifier}.{column_name}"

        # Validate column name format
        if not re.match(r"^[a-z][a-z0-9_]*$", column_name):
            raise ValueError(
                f"Invalid column name '{column_name}': must be lowercase, start with a letter, "
                "and contain only letters, numbers, and underscores"
            )

        table = self.get_table(table_identifier)

        # Validate data type (full PyIceberg type coverage incl. complex types)
        from core.iceberg_types import parse_iceberg_type

        iceberg_type = parse_iceberg_type(data_type)

        # Check column doesn't already exist
        existing_names = {f.name for f in table.schema().fields}
        if column_name in existing_names:
            raise ValueError(f"Column '{column_name}' already exists in table")

        # Validate 'after' column exists if specified
        if after and after not in existing_names:
            raise ValueError(f"Column '{after}' not found in table schema")

        try:
            # Build update schema transaction
            with table.update_schema() as update:
                # Add the column
                update.add_column(
                    path=column_name,
                    field_type=iceberg_type,
                    doc=doc,
                    required=not nullable,
                )

                # Position after specified column if requested
                if after:
                    update.move_after(column_name, after)

            # The commit above changed this table; evict the cached copy so readers
            # — including the REST load_table path, which reads with use_cache=True —
            # do not serve the pre-commit schema.
            self.invalidate_table_cache(table_identifier)

            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.ADD_COLUMN,
                resource_type=CatalogResourceType.COLUMN,
                resource_id=resource_id,
                metadata={"data_type": data_type, "nullable": nullable},
                duration_ms=duration_ms,
            )
        except Exception as e:
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.ADD_COLUMN,
                resource_type=CatalogResourceType.COLUMN,
                resource_id=resource_id,
                status=AuditStatus.ERROR,
                error_message=str(e),
                duration_ms=duration_ms,
            )
            raise

        return self.get_table_schema(table_identifier)

    @track_operation()
    def get_identifier_fields(self, table_identifier: str) -> list[str]:
        """Return the table's Iceberg identifier field names (sorted).

        These are the durable upsert-key authority (spec D1).
        """
        table = self.get_table(table_identifier)
        return sorted(table.schema().identifier_field_names())

    def set_identifier_fields(
        self, table_identifier: str, columns: list[str]
    ) -> list[str]:
        """Set (or clear, with an empty list) a table's identifier fields.

        Identifier fields are the upsert-key authority (spec D1). Iceberg
        requires them to be REQUIRED primitive non-float fields; optional
        columns are promoted to required automatically — but only after a
        scan proves the existing data contains no NULLs in them (promoting
        a column that holds NULLs would corrupt the table contract).

        Args:
            table_identifier: Full table path (catalog.namespace.table)
            columns: Key column names; empty list clears identifier fields

        Returns:
            The table's identifier field names after the update (sorted)

        Raises:
            ValueError: Unknown columns, float/double keys, or NULLs present
                in a column that would need promotion to required
        """
        start_time = time.perf_counter()
        table = self.get_table(table_identifier)
        schema = table.schema()
        existing = {f.name for f in schema.fields}
        unknown = [c for c in columns if c not in existing]
        if unknown:
            raise ValueError(
                f"Column(s) not found in {table_identifier}: {unknown}"
            )

        # Promote optional key columns to required — only when provably
        # NULL-free.
        optional = [
            c for c in columns if not schema.find_field(c).required
        ]
        if optional:
            from pyiceberg.expressions import IsNull

            for column in optional:
                null_count = table.scan(
                    row_filter=IsNull(column), selected_fields=(column,)
                ).count()
                if null_count:
                    raise ValueError(
                        f"Cannot use '{column}' as an identifier field: the "
                        f"column contains {null_count} NULL value(s). Clean "
                        "the data first, or choose different key columns."
                    )
            with table.update_schema(
                allow_incompatible_changes=True
            ) as update:
                for column in optional:
                    update.update_column(column, required=True)
            # Reload so set_identifier_fields sees the promoted schema
            self.invalidate_table_cache(table_identifier)
            table = self.get_table(table_identifier)

        try:
            with table.update_schema() as update:
                update.set_identifier_fields(*columns)
            self.invalidate_table_cache(table_identifier)

            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.UPDATE_TABLE,
                resource_type=CatalogResourceType.TABLE,
                resource_id=table_identifier,
                metadata={"identifier_fields": columns},
                duration_ms=duration_ms,
            )
        except ValueError:
            raise
        except Exception as e:
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.UPDATE_TABLE,
                resource_type=CatalogResourceType.TABLE,
                resource_id=table_identifier,
                status=AuditStatus.ERROR,
                error_message=str(e),
                metadata={"identifier_fields": columns},
                duration_ms=duration_ms,
            )
            raise

        refreshed = self.get_table(table_identifier)
        return sorted(refreshed.schema().identifier_field_names())

    def drop_column(
        self,
        table_identifier: str,
        column_name: str,
    ) -> list[dict[str, Any]]:
        """Drop a column from a table.

        Args:
            table_identifier: Full table path (catalog.namespace.table)
            column_name: Name of the column to drop

        Returns:
            Updated schema as list of field dictionaries

        Raises:
            ValueError: If column doesn't exist or is used in partition spec
        """
        start_time = time.perf_counter()
        resource_id = f"{table_identifier}.{column_name}"
        table = self.get_table(table_identifier)

        # Check column exists
        existing_names = {f.name for f in table.schema().fields}
        if column_name not in existing_names:
            raise ValueError(f"Column '{column_name}' not found in table schema")

        # Check column is not used in partition spec
        spec = table.spec()
        field_ids = {f.name: f.field_id for f in table.schema().fields}
        column_id = field_ids.get(column_name)

        for pf in spec.fields:
            if pf.source_id == column_id:
                raise ValueError(
                    f"Cannot drop column '{column_name}': it is used in the partition spec"
                )

        try:
            # Drop the column
            with table.update_schema() as update:
                update.delete_column(column_name)

            # The commit above changed this table; evict the cached copy so readers
            # — including the REST load_table path, which reads with use_cache=True —
            # do not serve the pre-commit schema.
            self.invalidate_table_cache(table_identifier)

            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.DROP_COLUMN,
                resource_type=CatalogResourceType.COLUMN,
                resource_id=resource_id,
                duration_ms=duration_ms,
            )
        except Exception as e:
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.DROP_COLUMN,
                resource_type=CatalogResourceType.COLUMN,
                resource_id=resource_id,
                status=AuditStatus.ERROR,
                error_message=str(e),
                duration_ms=duration_ms,
            )
            raise

        return self.get_table_schema(table_identifier)

    @track_operation()
    def rename_column(
        self,
        table_identifier: str,
        old_name: str,
        new_name: str,
    ) -> list[dict[str, Any]]:
        """Rename a column in a table.

        Args:
            table_identifier: Full table path (catalog.namespace.table)
            old_name: Current name of the column
            new_name: New name for the column

        Returns:
            Updated schema as list of field dictionaries

        Raises:
            ValueError: If old column doesn't exist, new name already exists,
                       or new name has invalid format
        """
        import re

        start_time = time.perf_counter()
        resource_id = f"{table_identifier}.{old_name}"
        table = self.get_table(table_identifier)

        # Check old column exists
        existing_names = {f.name for f in table.schema().fields}
        if old_name not in existing_names:
            raise ValueError(f"Column '{old_name}' not found in table schema")

        # Check new name doesn't exist
        if new_name in existing_names:
            raise ValueError(f"Column '{new_name}' already exists in table")

        # Validate new name format (lowercase, starts with letter, alphanumeric + underscore)
        if not re.match(r"^[a-z][a-z0-9_]*$", new_name):
            raise ValueError(
                f"Invalid column name '{new_name}': must be lowercase, start with a letter, "
                "and contain only letters, numbers, and underscores"
            )

        try:
            # Rename the column
            with table.update_schema() as update:
                update.rename_column(old_name, new_name)

            # The commit above changed this table; evict the cached copy so readers
            # — including the REST load_table path, which reads with use_cache=True —
            # do not serve the pre-commit schema.
            self.invalidate_table_cache(table_identifier)

            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.RENAME_COLUMN,
                resource_type=CatalogResourceType.COLUMN,
                resource_id=resource_id,
                metadata={"old_name": old_name, "new_name": new_name},
                duration_ms=duration_ms,
            )
        except Exception as e:
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.RENAME_COLUMN,
                resource_type=CatalogResourceType.COLUMN,
                resource_id=resource_id,
                status=AuditStatus.ERROR,
                error_message=str(e),
                duration_ms=duration_ms,
            )
            raise

        return self.get_table_schema(table_identifier)

    @track_operation()
    def update_column(
        self,
        table_identifier: str,
        column_name: str,
        new_type: Optional[str] = None,
        doc: Optional[str] = None,
        make_optional: bool = False,
    ) -> list[dict[str, Any]]:
        """Update a column's properties (type widening, documentation, nullability).

        Type widening is only allowed for:
        - int/integer -> long
        - float -> double

        Args:
            table_identifier: Full table path (catalog.namespace.table)
            column_name: Name of the column to update
            new_type: New type for the column (only type widening allowed)
            doc: New documentation for the column
            make_optional: If True, make a required column optional

        Returns:
            Updated schema as list of field dictionaries

        Raises:
            ValueError: If column doesn't exist or type change is not allowed
        """
        start_time = time.perf_counter()
        resource_id = f"{table_identifier}.{column_name}"
        table = self.get_table(table_identifier)

        # Find the column
        field = None
        for f in table.schema().fields:
            if f.name == column_name:
                field = f
                break

        if field is None:
            raise ValueError(f"Column '{column_name}' not found in table schema")

        # Validate type widening if requested
        iceberg_type = None
        if new_type:
            current_type = str(field.field_type).lower()
            new_type_lower = new_type.lower()

            # Allowed widenings per Iceberg spec
            allowed_widenings = {
                ("int", "long"),
                ("integer", "long"),
                ("float", "double"),
            }

            if (current_type, new_type_lower) not in allowed_widenings:
                raise ValueError(
                    f"Cannot change column '{column_name}' from {current_type} to {new_type}. "
                    f"Only type widening is allowed: int->long, float->double"
                )

            iceberg_type = TYPE_MAP.get(new_type_lower)
            if iceberg_type is None:
                raise ValueError(f"Unknown data type: {new_type}")

        try:
            # Build update transaction
            with table.update_schema() as update:
                if new_type and iceberg_type:
                    update.update_column(column_name, field_type=iceberg_type)

                if doc is not None:
                    update.update_column(column_name, doc=doc)

                if make_optional and field.required:
                    update.make_column_optional(column_name)

            # The commit above changed this table; evict the cached copy so readers
            # — including the REST load_table path, which reads with use_cache=True —
            # do not serve the pre-commit schema.
            self.invalidate_table_cache(table_identifier)

            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.UPDATE_COLUMN,
                resource_type=CatalogResourceType.COLUMN,
                resource_id=resource_id,
                metadata={
                    "new_type": new_type,
                    "doc_updated": doc is not None,
                    "made_optional": make_optional,
                },
                duration_ms=duration_ms,
            )
        except Exception as e:
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.UPDATE_COLUMN,
                resource_type=CatalogResourceType.COLUMN,
                resource_id=resource_id,
                status=AuditStatus.ERROR,
                error_message=str(e),
                duration_ms=duration_ms,
            )
            raise

        return self.get_table_schema(table_identifier)

    def reorder_column(
        self,
        table_identifier: str,
        column_name: str,
        position: str,
    ) -> list[dict[str, Any]]:
        """Reorder a column in the table schema.

        Args:
            table_identifier: Full table path (catalog.namespace.table)
            column_name: Name of the column to move
            position: Target position - either "first" or "after:{column_name}"

        Returns:
            Updated schema as list of field dictionaries

        Raises:
            ValueError: If column doesn't exist or position is invalid
        """
        table = self.get_table(table_identifier)

        # Check column exists
        existing_names = {f.name for f in table.schema().fields}
        if column_name not in existing_names:
            raise ValueError(f"Column '{column_name}' not found in table schema")

        # Parse position
        position_lower = position.lower().strip()

        with table.update_schema() as update:
            if position_lower == "first":
                update.move_first(column_name)
            elif position_lower.startswith("after:"):
                # Extract column name from position (use original for case-sensitivity)
                # Column names in Iceberg are case-sensitive, so preserve the user's input
                after_column = position[6:].strip()
                if not after_column:
                    raise ValueError("Column name required after 'after:'")
                if after_column not in existing_names:
                    raise ValueError(f"Column '{after_column}' not found in table schema")
                update.move_after(column_name, after_column)
            else:
                raise ValueError(
                    f"Invalid position '{position}': must be 'first' or 'after:{{column_name}}'"
                )

        # The commit above changed this table; evict the cached copy so readers
        # — including the REST load_table path, which reads with use_cache=True —
        # do not serve the pre-commit schema.
        self.invalidate_table_cache(table_identifier)
        return self.get_table_schema(table_identifier)

    def get_schema_history(self, table_identifier: str) -> list[dict[str, Any]]:
        """Get the schema version history for a table.

        Args:
            table_identifier: Full table path (catalog.namespace.table)

        Returns:
            List of schema versions with fields information
        """
        table = self.get_table(table_identifier)
        metadata = table.metadata

        history = []
        for schema in metadata.schemas:
            fields = [
                {
                    "field_id": f.field_id,
                    "name": f.name,
                    "type": str(f.field_type),
                    "nullable": not f.required,
                    "doc": f.doc,
                }
                for f in schema.fields
            ]
            history.append({
                "schema_id": schema.schema_id,
                "fields": fields,
                "field_count": len(fields),
            })

        return history

    # =========================================================================
    # Row-Level Operation Methods
    # =========================================================================

    def _validate_filter_expression(self, filter_expression: str) -> None:
        """Validate filter expression format for safety.

        PyIceberg expects expressions like:
        - column = 'value'
        - column > 100
        - column IN ('a', 'b', 'c')

        NOT full SQL statements.

        Raises:
            ValueError: If filter contains dangerous SQL patterns
        """
        import re

        # Reject SQL comments
        if "--" in filter_expression or "/*" in filter_expression:
            raise ValueError("Filter expression cannot contain SQL comments")

        # Reject semicolons (statement terminators)
        if ";" in filter_expression:
            raise ValueError("Filter expression cannot contain semicolons")

        # Reject dangerous SQL keywords (case-insensitive)
        dangerous_patterns = [
            r"\bDROP\b",
            r"\bDELETE\b",
            r"\bINSERT\b",
            r"\bUPDATE\b",
            r"\bALTER\b",
            r"\bCREATE\b",
            r"\bEXEC\b",
            r"\bUNION\b",
            r"\bTRUNCATE\b",
        ]
        for pattern in dangerous_patterns:
            if re.search(pattern, filter_expression, re.IGNORECASE):
                raise ValueError("Filter expression contains forbidden SQL keyword")

    @track_operation()
    def delete_rows(
        self,
        table_identifier: str,
        filter_expression: str,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Delete rows from a table matching a filter expression.

        WARNING: This operation modifies data. Deleted data can be recovered
        by rolling back to a previous snapshot.

        Args:
            table_identifier: Full table path (catalog.namespace.table)
            filter_expression: SQL WHERE clause to identify rows to delete
            confirm: Must be True to execute the delete (safety guard)

        Returns:
            Dict with operation result info including new snapshot_id

        Raises:
            ValueError: If filter is empty/None or confirm is False
        """
        start_time = time.perf_counter()

        # Safety guard: require non-empty filter
        if not filter_expression or not filter_expression.strip():
            raise ValueError(
                "Filter expression is required. To delete all rows, use a filter "
                "that matches all rows (e.g., '1=1') with confirm=True"
            )

        # Validate filter for SQL injection patterns
        self._validate_filter_expression(filter_expression)

        # Safety guard: require confirmation
        if not confirm:
            raise ValueError(
                "Delete operation requires confirm=True. "
                "This will permanently delete matching rows."
            )

        table = self.get_table(table_identifier)
        old_snapshot = table.current_snapshot()
        old_snapshot_id = old_snapshot.snapshot_id if old_snapshot else None

        # Log the operation
        logger.warning(
            f"Deleting rows from {table_identifier} with filter: {filter_expression}"
        )

        try:
            # Perform the delete
            table.delete(delete_filter=filter_expression)

            # The commit above changed this table; evict the cached copy so readers
            # — including the REST load_table path, which reads with use_cache=True —
            # do not serve the pre-commit schema.
            self.invalidate_table_cache(table_identifier)

            # Get updated snapshot
            table = self.get_table(table_identifier)
            new_snapshot = table.current_snapshot()
            new_snapshot_id = new_snapshot.snapshot_id if new_snapshot else None

            logger.info(
                f"Delete completed on {table_identifier}: snapshot {old_snapshot_id} -> {new_snapshot_id}"
            )

            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.DELETE_ROWS,
                resource_type=CatalogResourceType.TABLE,
                resource_id=table_identifier,
                metadata={
                    "filter": filter_expression,
                    "previous_snapshot_id": old_snapshot_id,
                    "new_snapshot_id": new_snapshot_id,
                },
                duration_ms=duration_ms,
            )

            return {
                "table": table_identifier,
                "operation": "delete",
                "filter": filter_expression,
                # Convert to string to preserve precision (64-bit integers exceed JS Number.MAX_SAFE_INTEGER)
                "previous_snapshot_id": str(old_snapshot_id) if old_snapshot_id else None,
                "snapshot_id": str(new_snapshot_id) if new_snapshot_id else None,
                "success": True,
            }
        except Exception as e:
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.DELETE_ROWS,
                resource_type=CatalogResourceType.TABLE,
                resource_id=table_identifier,
                status=AuditStatus.ERROR,
                error_message=str(e),
                metadata={"filter": filter_expression},
                duration_ms=duration_ms,
            )
            raise

    @track_operation()
    def overwrite_filtered(
        self,
        table_identifier: str,
        arrow_table: pa.Table,
        filter_expression: str,
    ) -> dict[str, Any]:
        """Overwrite rows matching a filter with new data.

        This replaces all rows matching the filter with the provided data.
        The new data does not need to match the filter - the filter only
        determines which existing rows to remove.

        Args:
            table_identifier: Full table path (catalog.namespace.table)
            arrow_table: PyArrow Table with new data to write
            filter_expression: SQL WHERE clause identifying rows to replace

        Returns:
            Dict with operation result info including new snapshot_id

        Raises:
            ValueError: If filter is empty/None or schema doesn't match
        """
        start_time = time.perf_counter()

        # Safety guard: require non-empty filter
        if not filter_expression or not filter_expression.strip():
            raise ValueError(
                "Filter expression is required for overwrite_filtered. "
                "Use table.overwrite() directly for full table overwrite."
            )

        # Validate filter for SQL injection patterns
        self._validate_filter_expression(filter_expression)

        table = self.get_table(table_identifier)
        old_snapshot = table.current_snapshot()
        old_snapshot_id = old_snapshot.snapshot_id if old_snapshot else None

        # Log the operation
        logger.warning(
            f"Overwriting rows in {table_identifier} with filter: {filter_expression} "
            f"({arrow_table.num_rows} rows)"
        )

        try:
            # Perform the overwrite with filter
            table.overwrite(arrow_table, overwrite_filter=filter_expression)

            # The commit above changed this table; evict the cached copy so readers
            # — including the REST load_table path, which reads with use_cache=True —
            # do not serve the pre-commit schema.
            self.invalidate_table_cache(table_identifier)

            # Get updated snapshot
            table = self.get_table(table_identifier)
            new_snapshot = table.current_snapshot()
            new_snapshot_id = new_snapshot.snapshot_id if new_snapshot else None

            logger.info(
                f"Overwrite completed on {table_identifier}: snapshot {old_snapshot_id} -> {new_snapshot_id}"
            )

            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.OVERWRITE_FILTERED,
                resource_type=CatalogResourceType.TABLE,
                resource_id=table_identifier,
                metadata={
                    "filter": filter_expression,
                    "rows_written": arrow_table.num_rows,
                    "previous_snapshot_id": old_snapshot_id,
                    "new_snapshot_id": new_snapshot_id,
                },
                duration_ms=duration_ms,
            )

            return {
                "table": table_identifier,
                "operation": "overwrite",
                "filter": filter_expression,
                "rows_written": arrow_table.num_rows,
                # Convert to string to preserve precision (64-bit integers exceed JS Number.MAX_SAFE_INTEGER)
                "previous_snapshot_id": str(old_snapshot_id) if old_snapshot_id else None,
                "snapshot_id": str(new_snapshot_id) if new_snapshot_id else None,
                "success": True,
            }
        except Exception as e:
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            self._audit_log(
                operation=CatalogOperationType.OVERWRITE_FILTERED,
                resource_type=CatalogResourceType.TABLE,
                resource_id=table_identifier,
                status=AuditStatus.ERROR,
                error_message=str(e),
                metadata={
                    "filter": filter_expression,
                    "rows_to_write": arrow_table.num_rows,
                },
                duration_ms=duration_ms,
            )
            raise
