"""Mapping from CatalogOperationType to Event Hub stream and event type.

Each catalog audit operation maps to a (stream_key, event_type_string) pair.
Column operations route to events:schema; everything else to events:catalog.
"""

from models.audit import CatalogOperationType

# (stream_key, event_type)
CATALOG_EVENT_MAP: dict[CatalogOperationType, tuple[str, str]] = {
    # Namespace operations -> events:catalog
    CatalogOperationType.CREATE_NAMESPACE: ("events:catalog", "namespace.created"),
    CatalogOperationType.DROP_NAMESPACE: ("events:catalog", "namespace.dropped"),
    CatalogOperationType.UPDATE_NAMESPACE: ("events:catalog", "namespace.updated"),
    # Table operations -> events:catalog
    CatalogOperationType.CREATE_TABLE: ("events:catalog", "table.created"),
    CatalogOperationType.REGISTER_TABLE: ("events:catalog", "table.registered"),
    CatalogOperationType.DROP_TABLE: ("events:catalog", "table.dropped"),
    CatalogOperationType.UPDATE_TABLE: ("events:catalog", "table.updated"),
    # Row-level operations -> events:catalog
    CatalogOperationType.DELETE_ROWS: ("events:catalog", "rows.deleted"),
    CatalogOperationType.OVERWRITE_FILTERED: ("events:catalog", "rows.overwritten"),
    CatalogOperationType.ROLLBACK_TABLE: ("events:catalog", "table.rolledback"),
    # Domain operations -> events:catalog
    CatalogOperationType.CREATE_DOMAIN: ("events:catalog", "domain.created"),
    CatalogOperationType.DROP_DOMAIN: ("events:catalog", "domain.dropped"),
    # Column / schema operations -> events:schema
    CatalogOperationType.ADD_COLUMN: ("events:schema", "column.added"),
    CatalogOperationType.DROP_COLUMN: ("events:schema", "column.dropped"),
    CatalogOperationType.RENAME_COLUMN: ("events:schema", "column.renamed"),
    CatalogOperationType.UPDATE_COLUMN: ("events:schema", "column.updated"),
}
