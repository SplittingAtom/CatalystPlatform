"""Mapping from CatalogOperationType to Event Hub stream and event type.

Each catalog audit operation maps to a (stream_key, event_type_string) pair.
Column operations route to events:schema; everything else to events:catalog.
"""

from core import event_types
from models.audit import CatalogOperationType

# (stream_key, event_type)
CATALOG_EVENT_MAP: dict[CatalogOperationType, tuple[str, str]] = {
    # Namespace operations -> events:catalog
    CatalogOperationType.CREATE_NAMESPACE: ("events:catalog", event_types.NAMESPACE_CREATED),
    CatalogOperationType.DROP_NAMESPACE: ("events:catalog", event_types.NAMESPACE_DROPPED),
    CatalogOperationType.UPDATE_NAMESPACE: ("events:catalog", event_types.NAMESPACE_UPDATED),
    # Table operations -> events:catalog
    CatalogOperationType.CREATE_TABLE: ("events:catalog", event_types.TABLE_CREATED),
    CatalogOperationType.REGISTER_TABLE: ("events:catalog", event_types.TABLE_REGISTERED),
    CatalogOperationType.DROP_TABLE: ("events:catalog", event_types.TABLE_DROPPED),
    CatalogOperationType.PURGE_TABLE: ("events:catalog", event_types.TABLE_PURGED),
    CatalogOperationType.UPDATE_TABLE: ("events:catalog", event_types.TABLE_UPDATED),
    # Row-level operations -> events:catalog
    CatalogOperationType.DELETE_ROWS: ("events:catalog", event_types.ROWS_DELETED),
    CatalogOperationType.OVERWRITE_FILTERED: ("events:catalog", event_types.ROWS_OVERWRITTEN),
    CatalogOperationType.ROLLBACK_TABLE: ("events:catalog", event_types.TABLE_ROLLEDBACK),
    # Domain operations -> events:catalog
    CatalogOperationType.CREATE_DOMAIN: ("events:catalog", event_types.DOMAIN_CREATED),
    CatalogOperationType.DROP_DOMAIN: ("events:catalog", event_types.DOMAIN_DROPPED),
    # Column / schema operations -> events:schema
    CatalogOperationType.ADD_COLUMN: ("events:schema", event_types.COLUMN_ADDED),
    CatalogOperationType.DROP_COLUMN: ("events:schema", event_types.COLUMN_DROPPED),
    CatalogOperationType.RENAME_COLUMN: ("events:schema", event_types.COLUMN_RENAMED),
    CatalogOperationType.UPDATE_COLUMN: ("events:schema", event_types.COLUMN_UPDATED),
}
